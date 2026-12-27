#!/usr/bin/env python3
"""apply_env.py — turn ``labgrid-client -p <place> env`` into the two variables the cells read.

    NUCULA_CONSOLE_PORT=socket://<address>:<port>  the host's TCP serial relay (a NetworkService,
                                                 username ``nucula-console``); rfc2217:// when
                                                 the console is served as a NetworkSerialPort
    ACR_RELAY=<address>:<port>                    the read-only APDU relay (a NetworkService,
                                                 username ``acr-relay``)

    labgrid-client -p nfc-bench env | python3 tools/labgrid/apply_env.py

Prints ``export`` lines for a shell to ``eval``.  Exit 3 when a resource the
cells need is not in the place — naming it — so a run never starts a cell
against a board it did not get.
"""
from __future__ import annotations

import sys

RELAY_USER = "acr-relay"
CONSOLE_USER = "nucula-console"


def from_env_yaml(text: str) -> dict[str, str]:
    import yaml

    data = yaml.safe_load(text)
    out: dict[str, str] = {}
    for _place, target in (data.get("targets") or {}).items():
        for entry in (target or {}).get("resources") or []:
            if not isinstance(entry, dict):
                continue
            for cls, params in entry.items():
                params = params or {}
                if cls == "NetworkSerialPort" and "NUCULA_CONSOLE_PORT" not in out:
                    out["NUCULA_CONSOLE_PORT"] = f"rfc2217://{params['host']}:{params['port']}"
                elif cls == "NetworkService" and params.get("username") == CONSOLE_USER:
                    out.setdefault("NUCULA_CONSOLE_PORT", f"socket://{params['address']}:{params['port']}")
                elif cls == "NetworkService" and params.get("username") == RELAY_USER:
                    out["ACR_RELAY"] = f"{params['address']}:{params['port']}"
    return out


def main() -> int:
    text = sys.stdin.read()
    got = from_env_yaml(text)
    missing = [k for k in ("NUCULA_CONSOLE_PORT", "ACR_RELAY") if k not in got]
    for k, v in got.items():
        print(f"export {k}={v}")
    if missing:
        print(f"apply_env: the place does not carry {', '.join(missing)} — the boards are not "
              f"exported (run tools/labgrid/instance.sh check on the host)", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
