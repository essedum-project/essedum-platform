"""Essedum deployment entry point for the Network Triaging Agent (A2A-T, FastAPI).

Essedum's deployer detects the entry point (app.py) and the listening port from
this file, so the port is a literal in the uvicorn.run call below.
"""
import os
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import uvicorn  # noqa: E402

from triaging_agent.agent import app, bootstrap_registration  # noqa: E402,F401


def _register_in_background() -> None:
    # Never block or fail startup: Adapter/proxy may be unreachable in Essedum.
    try:
        bootstrap_registration()
    except Exception as exc:  # noqa: BLE001
        print(f"[app] bootstrap_registration failed (non-fatal): {exc}", flush=True)


if __name__ == "__main__":
    if os.environ.get("AUTO_REGISTER", "false").strip().lower() in ("1", "true", "yes", "on"):
        threading.Thread(target=_register_in_background, daemon=True).start()
    uvicorn.run(app, host="0.0.0.0", port=8080)
