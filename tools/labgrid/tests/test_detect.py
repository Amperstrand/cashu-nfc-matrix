"""Unit tests for tools/labgrid/detect.py — the planning core on faked USB lists.

Plain ``python3 -m pytest tools/labgrid/tests -q``: no hardware, no labgrid
needed (the labgrid-parser check skips when the package is absent).
"""
from __future__ import annotations

import importlib.util
import json
import os

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)


@pytest.fixture(scope="module")
def detect():
    spec = importlib.util.spec_from_file_location("lg_detect", os.path.join(TOOLS, "detect.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def catalogue():
    with open(os.path.join(TOOLS, "catalogue.json")) as f:
        return json.load(f)


def dev(vid, pid, serial="", ttys=(), by_id=(), cls="00", manufacturer="", product="",
        seat="pci-0000:00:14.0-usb-0:1"):
    return {"sysfs": "1-1", "vid": vid, "pid": pid, "serial": serial, "class": cls,
            "manufacturer": manufacturer, "product": product, "seat": seat,
            "ttys": list(ttys), "by_id": list(by_id)}


BY_ID = "/dev/serial/by-id/usb-Espressif_USB_JTAG_serial_debug_unit_90:DA:72:9A:50:18-if00"
NUCULA = dev("303a", "1001", "90:DA:72:9A:50:18", ["/dev/ttyACM0"], [BY_ID],
             manufacturer="Espressif", product="USB JTAG/serial debug unit")
ACR = dev("072f", "223b", manufacturer="ACS", product="ACR1252 Dual Reader")
PHONE = dev("04e8", "6860", "RF8NB01ZYAH", manufacturer="SAMSUNG", product="SAMSUNG_Android")


def run(detect, catalogue, devices, **kw):
    args = dict(address="192.0.2.10", relay_port=20410, host="hp-test", now="2026-12-27T00:00:00Z")
    args.update(kw)
    return detect.plan(devices, catalogue, **args)


def place(p, name):
    return {x["name"]: x for x in p["places"]}[name]


def test_full_bench(detect, catalogue):
    p = run(detect, catalogue, [NUCULA, ACR, PHONE, dev("1d6b", "0002", cls="09")])
    g = p["groups"]
    assert set(g) == {"nucula-c3", "acr1252", "phone"}
    assert g["nucula-c3"]["NetworkService"] == {
        "username": "nucula-console", "port": 20411, "address": "192.0.2.10"}  # no speed: NetworkService has none
    assert BY_ID in g["nucula-c3"]["_comment"]  # the path the relay opens on the host
    assert p["report"]["consoles"] == [{"group": "nucula-c3", "key": "nucula-c3", "speed": 115200,
                                        "port": BY_ID, "listen_port": 20411}]
    assert g["acr1252"]["NetworkService"] == {"username": "acr-relay", "port": 20410,
                                              "address": "192.0.2.10"}
    assert g["phone"]["USBDevice"]["match"] == "ID_VENDOR_ID=04e8 ID_MODEL_ID=6860 ID_SERIAL_SHORT=RF8NB01ZYAH"
    assert place(p, "nucula-c3")["matches"] == ["*/nucula-c3/NetworkService"]
    assert place(p, "acr1252")["matches"] == ["*/acr1252/NetworkService"]
    assert place(p, "nfc-bench")["matches"] == ["*/acr1252/NetworkService",
                                               "*/nucula-c3/NetworkService"]
    assert place(p, "phone")["matches"] == ["*/phone/USBDevice"]
    r = p["report"]
    assert r["missing"] == [] and r["unclaimed"] == [] and r["placeholders"] == []
    assert set(r["found"]) == {"nucula-c3", "acr1252u", "s20-fe"}


def test_absent_devices_leave_placeholder_places(detect, catalogue):
    p = run(detect, catalogue, [NUCULA])
    assert set(p["groups"]) == {"nucula-c3"}
    assert place(p, "nucula-c3")["matches"] == ["*/nucula-c3/NetworkService"]
    assert p["report"]["consoles"][0]["listen_port"] == 20411
    for name in ("acr1252", "nfc-bench", "phone"):
        assert place(p, name)["matches"] == [], name
        assert place(p, name)["comment"].startswith("PLACEHOLDER:")
    assert "acr1252u" in place(p, "nfc-bench")["comment"]
    assert p["report"]["missing"] == ["acr1252u", "s20-fe"]
    assert sorted(p["report"]["placeholders"]) == ["acr1252", "nfc-bench", "phone"]


def test_unclaimed_devices_are_visible_not_usable(detect, catalogue):
    omnikey = dev("076b", "3021", manufacturer="OMNIKEY", product="Smart Card Reader USB")
    hub = dev("1d6b", "0003", cls="09")
    bt = dev("0bda", "4852", "00e04c000001", cls="e0")
    p = run(detect, catalogue, [ACR, omnikey, hub, bt])
    assert set(p["groups"]) == {"acr1252", "unclaimed-076b-3021", "unclaimed-0bda-4852"}
    assert p["groups"]["unclaimed-076b-3021"]["USBDevice"] == {
        "match": "ID_VENDOR_ID=076b ID_MODEL_ID=3021"}
    assert p["groups"]["unclaimed-0bda-4852"]["USBDevice"]["match"].endswith("ID_SERIAL_SHORT=00e04c000001")
    assert place(p, "unclaimed-076b-3021")["matches"] == ["*/unclaimed-076b-3021/USBDevice"]
    assert place(p, "unclaimed-076b-3021")["comment"].startswith("UNCLAIMED device 076b:3021")
    assert len(p["report"]["unclaimed"]) == 2


def test_the_serial_pins_the_row(detect, catalogue):
    other = dict(NUCULA, serial="AA:BB:CC:DD:EE:FF")
    p = run(detect, catalogue, [other])
    assert "nucula-c3" not in p["groups"]
    assert "unclaimed-303a-1001" in p["groups"]
    assert "nucula-c3" in p["report"]["missing"]


def test_two_readers_get_their_own_group_and_port(detect, catalogue):
    second = dict(ACR, seat="pci-0000:00:14.0-usb-0:7")
    two_boards = run(detect, catalogue, [NUCULA, dict(NUCULA, seat="pci-0000:00:14.0-usb-0:5")])
    assert two_boards["groups"]["nucula-c3-2"]["NetworkService"]["port"] == 20412
    p = run(detect, catalogue, [ACR, second])
    assert p["groups"]["acr1252"]["NetworkService"]["port"] == 20410
    assert p["groups"]["acr1252-2"]["NetworkService"]["port"] == 20411
    assert "one of several" in p["groups"]["acr1252-2"]["_comment"]
    assert place(p, "acr1252")["matches"] == ["*/acr1252-2/NetworkService",
                                             "*/acr1252/NetworkService"]


def test_a_console_row_without_a_tty_is_refused(detect, catalogue):
    with pytest.raises(SystemExit, match="has no tty"):
        run(detect, catalogue, [dict(NUCULA, by_id=[], ttys=[])])


def test_env_yaml_round_trips(detect, catalogue):
    p = run(detect, catalogue, [NUCULA, ACR, PHONE])
    text = detect.render_env(p["groups"], ["GENERATED", "generated: 2026-12-27T00:00:00Z"])
    yaml = pytest.importorskip("yaml")
    data = yaml.safe_load(text)
    assert data["nucula-c3"]["NetworkService"] == {
        "username": "nucula-console", "port": 20411, "address": "192.0.2.10"}
    assert data["acr1252"]["NetworkService"]["port"] == 20410
    assert all(not ln or ln.startswith("#") or ln.startswith(" ") or ln.rstrip().endswith(":")
               for ln in text.splitlines()), "a '#' line would be a Jinja statement"
    assert "## generated: 2026-12-27T00:00:00Z" in text
    assert not any(ln.startswith("## generated:") for ln in detect.strip_time(text))


def test_env_yaml_passes_labgrid_exporter_parser(detect, catalogue):
    pytest.importorskip("labgrid")
    p = run(detect, catalogue, [NUCULA, ACR, PHONE])
    text = detect.render_env(p["groups"], ["GENERATED"])
    problems, tokens = detect.validate_labgrid(text)
    assert problems == []
    assert len(tokens) == 1 and tokens[0].startswith("phone/USBDevice")


def test_check_ignores_only_the_generation_time(detect, catalogue):
    a = detect.render_env({"g": {"_comment": "c", "USBDevice": {"match": "ID_VENDOR_ID=1d6b"}}},
                          ["generated: 2026-12-27T00:00:00Z"])
    b = detect.render_env({"g": {"_comment": "c", "USBDevice": {"match": "ID_VENDOR_ID=1d6b"}}},
                          ["generated: 2026-12-28T00:00:00Z"])
    c = detect.render_env({"g": {"_comment": "c", "USBDevice": {"match": "ID_VENDOR_ID=072f"}}},
                          ["generated: 2026-12-28T00:00:00Z"])
    assert detect.strip_time(a) == detect.strip_time(b)
    assert detect.strip_time(a) != detect.strip_time(c)


def test_catalogue_names_the_three_bench_devices(catalogue):
    rows = {r["key"]: r for r in catalogue["devices"]}
    assert rows["acr1252u"]["match"] == {"vid": "072f", "pid": "223b"}
    assert rows["acr1252u"]["role"] == "nfc-reader" and "acr1252" in rows["acr1252u"]["places"]
    assert rows["nucula-c3"]["match"] == {"vid": "303a", "pid": "1001", "serial": "90:DA:72:9A:50:18"}
    assert rows["nucula-c3"]["role"] == "esp32-console"
    assert rows["s20-fe"]["match"] == {"vid": "04e8", "pid": "6860"}
    assert rows["s20-fe"]["role"] == "phone" and list(rows["s20-fe"]["places"]) == ["phone"]
    for r in rows.values():
        assert "nfc-bench" in r["places"] or r["key"] == "s20-fe"


def test_static_tokens_carry_their_match_as_a_string(detect, catalogue):
    """2026-12-27, found by running labgrid 26.0's exporter: a static token's
    params go to the coordinator as protobuf map values - scalars only - so a
    mapping match kills the export; an exported class builds its resource
    locally and needs the mapping."""
    pytest.importorskip("labgrid")
    import copy

    token = run(detect, catalogue, [PHONE])
    assert isinstance(token["groups"]["phone"]["USBDevice"]["match"], str)
    # a catalogue row may still ask for labgrid's own serving of a serial port
    alt = copy.deepcopy(catalogue)
    for r in alt["devices"]:
        if r["key"] == "nucula-c3":
            r.update(resource="USBSerialPort", resource_params={"speed": 115200})
            r.pop("relay", None)
    served = run(detect, alt, [NUCULA])
    match = served["groups"]["nucula-c3"]["USBSerialPort"]["match"]
    assert isinstance(match, dict) and match["ID_SERIAL_SHORT"] == "90:DA:72:9A:50:18"
    assert served["report"]["consoles"] == []  # nothing for instance.sh to relay
    good = detect.render_env({**token["groups"], **served["groups"]}, ["GENERATED"])
    assert detect.validate_labgrid(good)[0] == []
    bad = good.replace("match: 'ID_VENDOR_ID=04e8 ID_MODEL_ID=6860 ID_SERIAL_SHORT=RF8NB01ZYAH'",
                       "match:\n      ID_VENDOR_ID: '04e8'")
    problems, _ = detect.validate_labgrid(bad)
    assert problems and "cannot be sent to the coordinator" in problems[0]


