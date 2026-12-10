"""Every N seconds list Jobs labelled essedum/run and post their state to ICIP.
ICIP answers by calling POST /training/runs/{taskId}/stop for Jobs it no longer considers active.
Stateless and idempotent (idempotencyKey), so executor restarts and 1-3 replicas are safe."""
import logging
import threading
from datetime import datetime, timezone

import requests

import config as C

log = logging.getLogger(__name__)


def _envelope(job, st):
    labels = job.metadata.labels or {}
    run_id, attempt = labels.get(C.L_RUN), int(labels.get(C.L_ATTEMPT, 1))
    return run_id, {
        "type": "EXECUTOR_STATE", "runId": run_id, "attempt": attempt,
        "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "idempotencyKey": f"{run_id}:{attempt}:state:{st['state']}:{st.get('reason') or ''}",
        "payload": {"taskId": job.metadata.name, **st},
    }


def reconcile_once(svc, session=requests):
    if not C.ICIP_BASE_URL:
        return 0
    sent = 0
    headers = {"Authorization": f"Bearer {C.ICIP_INTERNAL_TOKEN}"} if C.ICIP_INTERNAL_TOKEN else {}
    for job, st in svc.list_runs():
        run_id, body = _envelope(job, st)
        if not run_id:
            continue
        url = C.ICIP_BASE_URL + C.ICIP_EVENTS_PATH.format(run_id=run_id)
        try:
            session.post(url, json=body, headers=headers, timeout=C.ICIP_TIMEOUT).raise_for_status()
            sent += 1
        except Exception as e:  # ICIP unreachable: retry on next tick
            log.warning("reconcile post failed for %s: %s", job.metadata.name, type(e).__name__)
    return sent


def start(svc, stop_event: threading.Event):
    def loop():
        while not stop_event.is_set():
            try:
                reconcile_once(svc)
            except Exception:
                log.exception("reconcile cycle failed")
            stop_event.wait(C.RECONCILE_INTERVAL)
    t = threading.Thread(target=loop, daemon=True, name="reconciler")
    t.start()
    return t
