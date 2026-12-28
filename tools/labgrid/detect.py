#!/usr/bin/env python3
"""detect.py — this host's labgrid exporter config and place list, generated from its USB.

Every ephemeral machine that owns bench hardware runs its own labgrid
instance (coordinator + exporter).  Its exporter config is not written by
hand: this tool walks the host's USB (sysfs — ``lsusb`` is not needed),
looks every device up in ``catalogue.json`` and emits

  ``env.yaml``     the exporter config: one group per recognised device,
                   the resource class the catalogue names for it
  ``places.json``  the places of this coordinator: name, comment, match
                   patterns (the shape of conwrt-bench ``labgrid/seed.yaml``)
  ``report.json``  what was found, what the catalogue expects and did not
                   find, what is attached but uncatalogued

Rules
  * a device with a catalogue row becomes that row's group and resource
    (``nucula-c3`` → ``USBSerialPort`` served by ser2net on acquire,
    ``acr1252`` → the read-only APDU relay as ``NetworkService``);
  * a device without a row is ``unclaimed-<vid>-<pid>``: a place and a
    static ``USBDevice`` token — visible in ``labgrid-client resources``,
    not usable (no driver binds to it);
  * a row whose device is NOT on the host is a placeholder place with no
    match: it exists by name, it acquires nothing, and the next run with
    the device attached fills it in.  A place that needs two devices
    (``nfc-bench``) is a placeholder while either is missing;
  * two devices on one row (two readers) get ``-2``, ``-3`` groups and a
    port of their own;
  * a console row (``"relay": "console"``) is served by the TCP serial
    relay ``tools/labgrid/serial_relay.py``: ``report.json`` names the port
    to open and the TCP port to listen on; the read-only ACR relay listens
    on 20410 (then 20411 …) from ``--relay-port``, consoles from
    ``--serial-relay-port``.

Usage (on the machine that owns the hardware)::

    python3 tools/labgrid/detect.py --address <addr clients reach> --name <exporter name> -o <state dir>
    python3 tools/labgrid/detect.py --check <state dir>/env.yaml      # drift tripwire

``--check`` re-generates and compares the exporter config with the file on
disk, ignoring the generation time: exit 0 same, 1 different (hardware
moved), 2 usage error.  ``--validate`` additionally loads the result through
labgrid's own exporter config parser when labgrid is installed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import socket
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CATALOGUE = os.path.join(HERE, "catalogue.json")
DEFAULT_RELAY_PORT = 20410     # the read-only ACR relay, one port per reader
DEFAULT_SERIAL_RELAY_PORT = 20411  # the TCP serial relay of a console row, one port per console


# ------------------------------------------------------------------ sysfs


def _read(path: str) -> str:
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


def id_path(sysfs_name: str) -> str:
    """udev ``ID_PATH`` (``pci-0000:00:14.0-usb-0:2``) of a USB device: read from
    udevadm when it answers, else derived from the sysfs path."""
    sysfs = f"/sys/bus/usb/devices/{sysfs_name}"
    try:
        r = subprocess.run(["udevadm", "info", "--query=property", "--path", sysfs],
                           capture_output=True, text=True, timeout=10)
        for ln in r.stdout.splitlines():
            if ln.startswith("ID_PATH="):
                return ln.split("=", 1)[1].strip()
    except (OSError, subprocess.SubprocessError):
        pass
    parts = os.path.realpath(sysfs).split("/")  # …/pci-0000:00:14.0/usb1/1-2/1-2.3
    try:
        i = max(k for k, p in enumerate(parts) if p.startswith("pci-"))
        return f"{parts[i]}-usb-0:{parts[-1].split('-', 1)[1]}"
    except (ValueError, IndexError):
        return ""


def usb_devices() -> list[dict]:
    """One record per USB device on this host, from sysfs."""
    root = "/sys/bus/usb/devices"
    out: list[dict] = []
    for name in sorted(os.listdir(root)):
        p = f"{root}/{name}"
        vid = _read(f"{p}/idVendor")
        if not vid:
            continue  # an interface, not a device
        dev = {
            "sysfs": name, "vid": vid, "pid": _read(f"{p}/idProduct"),
            "serial": _read(f"{p}/serial"), "class": _read(f"{p}/bDeviceClass"),
            "manufacturer": _read(f"{p}/manufacturer"), "product": _read(f"{p}/product"),
            "seat": id_path(name), "ttys": [], "by_id": [],
        }
        for sub in sorted(os.listdir(p)):
            ttydir = f"{p}/{sub}/tty"
            if os.path.isdir(ttydir):
                dev["ttys"] += [f"/dev/{t}" for t in sorted(os.listdir(ttydir))]
        out.append(dev)
    byid = "/dev/serial/by-id"
    if os.path.isdir(byid):
        for link in sorted(os.listdir(byid)):
            real = os.path.realpath(f"{byid}/{link}")
            for dev in out:
                if real in dev["ttys"]:
                    dev["by_id"].append(f"{byid}/{link}")
    return out


# ------------------------------------------------------------------ plan


def _ignored(dev: dict, rules: list[dict]) -> bool:
    return any(all(dev.get(k) == v for k, v in r.items() if not k.startswith("_"))
               for r in rules)


def _matches_row(dev: dict, m: dict) -> bool:
    if dev["vid"].lower() != m["vid"].lower() or dev["pid"].lower() != m["pid"].lower():
        return False
    serial = m.get("serial")
    return not serial or dev["serial"].lower() == serial.lower()


def _describe(dev: dict) -> str:
    s = f"{dev['manufacturer']} {dev['product']}".strip() or "unknown device"
    ser = f" serial {dev['serial']}" if dev["serial"] else ""
    out = f"{s} [{dev['vid']}:{dev['pid']}{ser}], USB seat {dev['seat'] or '?'}"
    if dev["by_id"]:
        out += f", console by-id {dev['by_id'][0]}"
    return out


def _identity(dev: dict, seat: bool) -> dict:
    """A udev match naming exactly this device by identity."""
    m = {"ID_VENDOR_ID": dev["vid"], "ID_MODEL_ID": dev["pid"]}
    if dev["serial"]:
        m["ID_SERIAL_SHORT"] = dev["serial"]
    if seat and dev["seat"]:
        m["ID_PATH"] = dev["seat"]
    return m


def _identity_str(dev: dict) -> str:
    """The same match as one string — the only form a static token may carry:
    the exporter sends a token's params to the coordinator as protobuf map
    values (scalars), while an exported class builds its resource locally and
    takes the mapping.  labgrid 26.0, verified 2026-12-27 by running the exporter."""
    return " ".join(f"{k}={v}" for k, v in _identity(dev, seat=False).items())


def _resource(row: dict, dev: dict, n: int, address: str, relay_port: int,
              serial_relay_port: int = DEFAULT_SERIAL_RELAY_PORT) -> tuple[str, dict]:
    """The (class, params) one catalogue row becomes for one attached device."""
    cls = row["resource"]
    params = dict(row.get("resource_params", {}))
    if cls == "USBSerialPort":
        # labgrid 26.0 selects a USBSerialPort by udev match and takes the port
        # from the device it finds (a `port:` alone would match ANY usb tty);
        # identity first, the USB seat only when the row has several devices
        if not dev["ttys"]:
            raise SystemExit(f"{row['key']}: {dev['vid']}:{dev['pid']} has no tty — not a console")
        params.pop("port", None)
        params["match"] = _identity(dev, seat=(n > 1))
    elif cls == "NetworkService":
        if row.get("relay") == "console" and not dev["ttys"]:
            raise SystemExit(f"{row['key']}: {dev['vid']}:{dev['pid']} has no tty — not a console")
        params["address"] = address
        base = serial_relay_port if row.get("relay") == "console" else relay_port
        params["port"] = base + n - 1
    elif cls == "USBDevice":
        params = {"match": _identity_str(dev)}
    else:
        raise SystemExit(f"{row['key']}: catalogue resource '{cls}' is not one this tool emits")
    return cls, params


def plan(devices: list[dict], catalogue: dict, *, address: str, relay_port: int,
         host: str, now: str, serial_relay_port: int = DEFAULT_SERIAL_RELAY_PORT) -> dict:
    """Pure: the exporter groups, the places and the report for a device list."""
    found: dict[str, list[dict]] = {r["key"]: [] for r in catalogue["devices"]}
    unclaimed: dict[str, dict] = {}
    for dev in devices:
        if _ignored(dev, catalogue.get("ignore", [])):
            continue
        row = next((r for r in catalogue["devices"] if _matches_row(dev, r["match"])), None)
        if row is None:
            unclaimed.setdefault(f"{dev['vid']}:{dev['pid']}", dev)
        else:
            found[row["key"]].append(dev)

    groups: dict[str, dict] = {}
    places: dict[str, dict] = {}
    feeds: dict[str, set[str]] = {}
    missing: list[str] = []
    consoles: list[dict] = []   # the TCP serial relays instance.sh has to run
    for row in catalogue["devices"]:
        devs = found[row["key"]]
        for pname, pcom in row["places"].items():
            places.setdefault(pname, {"comment": pcom, "matches": []})
            feeds.setdefault(pname, set()).add(row["key"])
        if not devs:
            missing.append(row["key"])
            continue
        for n, dev in enumerate(devs, 1):
            g = f"{row['group']}-{n}" if len(devs) > 1 and n > 1 else row["group"]
            cls, params = _resource(row, dev, n, address, relay_port, serial_relay_port)
            if cls == "NetworkService" and row.get("relay") == "console":
                # the baud is the relay's (report.json -> instance.sh), not an attribute of a NetworkService
                speed = params.pop("speed", 115200)
                consoles.append({"group": g, "key": row["key"], "speed": speed,
                                 "port": dev["by_id"][0] if dev["by_id"] else dev["ttys"][0],
                                 "listen_port": params["port"]})
            note = f"{row['key']} ({row['role']}): {_describe(dev)}"
            if len(devs) > 1:
                # several on one row: each group is its own (by-id path, relay port,
                # or a match that names the USB seat), so the seats cannot swap
                note += " — one of several on this row"
            groups[g] = {"_comment": note, cls: params}
            for pname in row["places"]:
                places[pname]["matches"].append(f"*/{g}/{cls}")

    for key, dev in unclaimed.items():
        vid, pid = key.split(":")
        g = f"unclaimed-{vid}-{pid}"
        groups[g] = {
            "_comment": f"UNCLAIMED {_describe(dev)}: no row in catalogue.json — visible, "
                        f"not usable (static presence token; no driver binds to it)",
            "USBDevice": {"match": _identity_str(dev)},
        }
        places[g] = {"comment": f"UNCLAIMED device {vid}:{pid} on {host} — add a catalogue.json "
                                f"row (or an ignore rule) to give it a role",
                     "matches": [f"*/{g}/USBDevice"]}

    # a place fed by a row whose device is absent is a placeholder: no match at all
    placeholders = []
    for pname, keys in feeds.items():
        absent = sorted(k for k in keys if k in missing)
        if absent:
            places[pname]["matches"] = []
            places[pname]["comment"] = (
                f"PLACEHOLDER: {', '.join(absent)} is not on {host}'s USB (generated {now}) — "
                f"no match until tools/labgrid/detect.py runs again with it attached. "
                f"Meant to be: {places[pname]['comment']}")
            placeholders.append(pname)

    return {
        "groups": groups,
        "places": [{"name": n, "comment": p["comment"], "matches": sorted(set(p["matches"]))}
                   for n, p in sorted(places.items())],
        "report": {
            "host": host, "generated": now, "address": address, "relay_port": relay_port,
            "found": {k: [_describe(d) for d in v] for k, v in found.items() if v},
            "missing": missing,
            "unclaimed": [_describe(d) for d in unclaimed.values()],
            "placeholders": placeholders,
            "consoles": consoles,
        },
    }


# ------------------------------------------------------------------ render


def _y(v) -> str:
    """A YAML value: numbers bare, strings single-quoted (a PID like 1001 or a
    serial with colons must not be read as anything but a string)."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    return "'" + str(v).replace("'", "''") + "'"


def render_env(groups: dict, header: list[str]) -> str:
    out = [f"## {ln}" for ln in header] + [""]
    for g in sorted(groups):
        out.append(f"{g}:")
        for cls, params in groups[g].items():
            if cls.startswith("_"):
                continue
            out.append(f"  ## {groups[g]['_comment']}")
            out.append(f"  {cls}:")
            for k, v in params.items():
                if isinstance(v, dict):
                    out.append(f"    {k}:")
                    out += [f"      {kk}: {_y(vv)}" for kk, vv in v.items()]
                else:
                    out.append(f"    {k}: {_y(v)}")
        out.append("")
    return "\n".join(out).rstrip("\n") + "\n"


def validate_labgrid(env_yaml: str):
    """Check the config the way the exporter reads it (labgrid 26.0,
    ``Exporter.add_resource``): a class with an export backend is a real,
    udev-polled resource and its parameters must construct; a class without
    one is a static presence entry — advertised unconditionally, ``avail``
    never goes false, no driver binds to it — which is right for a token
    and wrong for anything else, so it is reported.

    Returns ``(problems, tokens)``; ``(None, [])`` when labgrid is not
    installed here (only the YAML is parsed then)."""
    try:
        import yaml
    except ImportError:
        return ["PyYAML is not installed: cannot parse the YAML"], []
    data = yaml.safe_load(env_yaml)
    problems, tokens = [], []
    for g, res in data.items():
        if not isinstance(res, dict) or not res:
            problems.append(f"group {g} has no resource")
    try:
        import contextlib
        import io
        import tempfile

        from labgrid.factory import InvalidConfigError, target_factory
        from labgrid.remote.config import ResourceConfig
        from labgrid.remote.exporter import ResourceEntry, exports
        from labgrid.target import Target
    except ImportError:
        return None, []
    with tempfile.TemporaryDirectory() as d:
        fn = os.path.join(d, "env.yaml")
        with open(fn, "w") as f:
            f.write(env_yaml)
        with contextlib.redirect_stdout(io.StringIO()):  # ResourceConfig pprints what it loads
            data = ResourceConfig(fn, {}).data
        for g, res in data.items():
            for rname, params in res.items():
                params = dict(params or {})
                cls = params.pop("cls", rname)
                if cls in exports:
                    try:
                        target_factory.make_resource(Target(name=str(g)), cls, str(rname), params)
                    except (InvalidConfigError, TypeError) as e:
                        problems.append(f"{g}/{rname} ({cls}): {e}")
                elif cls != "location":
                    try:  # the way add_resource prepares a static entry for the coordinator
                        from labgrid.remote.common import ResourceEntry
                        ResourceEntry({"cls": cls, "avail": True,
                                       "params": {**params, "extra": {"proxy": "x", "proxy_required": False}}
                                       }).as_pb2()
                    except (ValueError, TypeError) as e:
                        problems.append(f"{g}/{rname} ({cls}): cannot be sent to the coordinator "
                                        f"({e}) — a static token takes scalar params only")
                    else:
                        tokens.append(f"{g}/{rname} ({cls}): static presence token — advertised "
                                      f"unconditionally, no driver binds to it")
    return problems, tokens


def strip_time(text: str) -> list[str]:
    return [ln for ln in text.splitlines() if not ln.startswith("## generated:")]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--catalogue", default=DEFAULT_CATALOGUE)
    ap.add_argument("-o", "--out", default=None, help="directory for env.yaml, places.json, report.json")
    ap.add_argument("--address", default=None,
                    help="address clients use to reach this host's resources (default: hostname)")
    ap.add_argument("--name", default="labgrid", help="exporter name (default: labgrid)")
    ap.add_argument("--relay-port", type=int, default=DEFAULT_RELAY_PORT,
                    help=f"first APDU-relay port; one per reader (default {DEFAULT_RELAY_PORT})")
    ap.add_argument("--serial-relay-port", type=int, default=DEFAULT_SERIAL_RELAY_PORT,
                    help=f"first TCP serial-relay port; one per console (default {DEFAULT_SERIAL_RELAY_PORT})")
    ap.add_argument("--check", metavar="FILE", help="compare with this env.yaml instead of writing; exit 1 on drift")
    ap.add_argument("--validate", action="store_true", help="load the result through labgrid's exporter parser")
    ap.add_argument("--json", action="store_true", help="print report.json on stdout")
    a = ap.parse_args()

    with open(a.catalogue) as f:
        catalogue = json.load(f)
    host = socket.gethostname()
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    p = plan(usb_devices(), catalogue, address=a.address or host, relay_port=a.relay_port,
             serial_relay_port=a.serial_relay_port, host=host, now=now)
    header = [
        "GENERATED FILE — regenerate, do not hand-edit.",
        "by tools/labgrid/detect.py (Amperstrand/cashu-nfc-matrix) from tools/labgrid/catalogue.json",
        f"generated: {now} on host: {host} exporter: {a.name} address: {p['report']['address']}",
        "regenerate: python3 tools/labgrid/detect.py --address <addr> --name <exporter> -o <dir>",
        "comment lines are '##': a line starting with one '#' is a Jinja statement to the exporter",
    ]
    env = render_env(p["groups"], header)
    rep = p["report"]

    if a.json:
        print(json.dumps(rep, indent=2))

    if a.check:
        with open(a.check) as f:
            old = f.read()
        if strip_time(old) == strip_time(env):
            print(f"same as {a.check}")
            return 0
        import difflib
        sys.stdout.writelines(difflib.unified_diff(strip_time(old), strip_time(env),
                                                   a.check, "regenerated", lineterm="", n=1))
        print("DRIFT: the hardware on this host is not what the exporter config was generated from")
        return 1

    if a.validate:
        problems, tokens = validate_labgrid(env)
        if problems is None:
            print("note: labgrid is not importable here — the YAML alone was parsed", file=sys.stderr)
        else:
            if problems:
                for p in problems:
                    print(f"INVALID: {p}", file=sys.stderr)
                return 2
            print("valid: labgrid's exporter parser accepts every group and resource class")
            for t in tokens:
                print(f"token:   {t}")

    if a.out:
        os.makedirs(a.out, exist_ok=True)
        with open(os.path.join(a.out, "env.yaml"), "w") as f:
            f.write(env)
        with open(os.path.join(a.out, "places.json"), "w") as f:
            json.dump({"generated": now, "host": host, "exporter": a.name,
                       "address": p["report"]["address"], "places": p["places"],
                   "consoles": p["report"]["consoles"]}, f, indent=2)
            f.write("\n")
        with open(os.path.join(a.out, "report.json"), "w") as f:
            json.dump(rep, f, indent=2)
            f.write("\n")
        print(f"wrote {a.out}/env.yaml places.json report.json")
    else:
        sys.stdout.write(env)

    for key, devs in rep["found"].items():
        for d in devs:
            print(f"found     {key}: {d}")
    for key in rep["missing"]:
        print(f"missing   {key}: on the catalogue, not on {host}'s USB (placeholder place)")
    for d in rep["unclaimed"]:
        print(f"unclaimed {d}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
