"""auto_approver.py — Auto-approval service for HITL executions.

Polls agent_proxy for pending approvals and auto-approves them.

TURN ON:
    python3 auto_approver.py
    # or in background:
    nohup python3 auto_approver.py >> auto_approver.out 2>&1 &

TURN OFF:
    kill $(pgrep -f auto_approver.py)
    # or just Ctrl+C if running in foreground

Configuration (env vars with defaults):
    PROXY_BASE      agent_proxy base URL   default: http://localhost:8082
    APPROVALS_PATH  pending approval API   default: /approvals/required
    POLL_INTERVAL   seconds between polls  default: 15
    AUTO_PLAN       plan text to send      default: "" (empty = use whatever plan
                                           was stored in the approval row)
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys

import httpx

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
PROXY_BASE    = os.getenv("PROXY_BASE",     "http://localhost:8082").rstrip("/")
APPROVALS_PATH = os.getenv("APPROVALS_PATH", "/approvals/required")
POLL_INTERVAL = int(os.getenv("POLL_INTERVAL", "15"))
AUTO_PLAN     = os.getenv("AUTO_PLAN", "")   # leave empty to use stored plan

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s auto_approver: %(message)s",
    stream=sys.stdout,
)
log = logging.getLogger("auto_approver")


# ---------------------------------------------------------------------------
# Core loop
# ---------------------------------------------------------------------------
async def poll_once(client: httpx.AsyncClient) -> None:
    """One poll cycle: fetch pending approvals and resume each one."""
    try:
        resp = await client.get(f"{PROXY_BASE}{APPROVALS_PATH}", timeout=10)
        resp.raise_for_status()
    except Exception as exc:
        log.warning("Could not fetch pending approvals: %s", exc)
        return

    pending: list[dict] = resp.json()
    if not pending:
        return

    log.info("Found %d pending approval(s)", len(pending))

    for approval in pending:
        exec_id = approval.get("execution_id")
        if not exec_id:
            continue
        if approval.get("approval_status") != "pending":
            log.info("Skipping non-pending approval row execution_id=%s", exec_id)
            continue
        if str(exec_id).startswith("ctx-"):
            log.warning("Skipping context_id row from approvals API: %s", exec_id)
            continue

        # Use stored plan if available, fall back to AUTO_PLAN env var
        plan = approval.get("plan") or AUTO_PLAN

        body = {
            "execution_id": exec_id,
            "interrupt_response": {
                "status": "approved",
                "edited_plan": plan,
            },
        }

        log.info("Auto-approving execution_id=%s", exec_id)
        try:
            resume_resp = await client.post(
                f"{PROXY_BASE}/executions/{exec_id}/resume",
                json=body,
                timeout=30,
            )
            if resume_resp.status_code == 200:
                log.info("Auto-approval accepted for exec_id=%s", exec_id)
            elif resume_resp.status_code == 400:
                # Gateway says "no pending interrupt" — already processed
                log.info(
                    "exec_id=%s already processed (400): %s",
                    exec_id, resume_resp.text[:200],
                )
            else:
                log.warning(
                    "Unexpected %s for exec_id=%s: %s",
                    resume_resp.status_code, exec_id, resume_resp.text[:200],
                )
        except Exception as exc:
            log.warning("Resume call failed for exec_id=%s: %s", exec_id, exc)


async def main() -> None:
    log.info(
        "Starting auto-approver | proxy=%s approvals_path=%s poll_interval=%ds",
        PROXY_BASE, APPROVALS_PATH, POLL_INTERVAL,
    )
    async with httpx.AsyncClient() as client:
        while True:
            await poll_once(client)
            await asyncio.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log.info("Stopped.")
