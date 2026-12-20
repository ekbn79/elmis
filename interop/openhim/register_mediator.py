"""Register the OpenHealth eLMIS mediator with OpenHIM core and send heartbeats.

Usage:
  OPENHIM_URL=https://openhim-core:8080 OPENHIM_USER=root@openhim.org OPENHIM_PASS=... \
  python register_mediator.py [--heartbeat]

OpenHIM's API uses basic auth on recent versions (v8+). Set OPENHIM_VERIFY=false only for
self-signed test certificates.
"""
import json
import os
import sys
import time
from pathlib import Path

import httpx

URL = os.getenv("OPENHIM_URL", "https://localhost:8080")
AUTH = (os.getenv("OPENHIM_USER", "root@openhim.org"), os.getenv("OPENHIM_PASS", ""))
VERIFY = os.getenv("OPENHIM_VERIFY", "true").lower() != "false"
CONFIG = json.loads((Path(__file__).parent / "mediator.json").read_text())


def register() -> None:
    r = httpx.post(f"{URL}/mediators", json=CONFIG, auth=AUTH, verify=VERIFY, timeout=20)
    r.raise_for_status()
    print("Mediator registered:", CONFIG["urn"])
    r = httpx.post(f"{URL}/mediators/{CONFIG['urn']}/channels",
                   json=[c["name"] for c in CONFIG["defaultChannelConfig"]], auth=AUTH, verify=VERIFY, timeout=20)
    print("Default channels installed:", r.status_code)


def heartbeat(start: float) -> None:
    r = httpx.post(f"{URL}/mediators/{CONFIG['urn']}/heartbeat", json={"uptime": time.time() - start},
                   auth=AUTH, verify=VERIFY, timeout=10)
    r.raise_for_status()


if __name__ == "__main__":
    register()
    if "--heartbeat" in sys.argv:
        started = time.time()
        while True:
            try:
                heartbeat(started)
            except httpx.HTTPError as exc:
                print("heartbeat failed:", exc)
            time.sleep(10)
