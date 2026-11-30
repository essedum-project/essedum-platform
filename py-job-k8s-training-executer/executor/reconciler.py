"""Periodic reconciliation: report Job states to ICIP.

The executor keeps no durable state. On startup and then every
`reconcile_interval` seconds it lists the Jobs it owns, and posts any run
whose state changed since the last report to the run's callback URL. ICIP
is the source of truth and decides what to delete. Reports carry an
idempotencyKey, so a repeated post after a restart is harmless.
"""
import logging
import threading
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Tuple

import requests

from .config import Config
from .k8s import K8sTrainingClient

log = logging.getLogger("essedum.training.reconciler")


def build_event(job: Dict[str, Any]) -> Dict[str, Any]:
    state = job["state"]
    run_id, attempt = job["runId"], job["attempt"]
    return {
        "type": "EXECUTOR_STATE",
        "runId": run_id,
        "attempt": attempt,
        "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "idempotencyKey": f"{run_id}:{attempt}:state:{state}",
        "payload": {
            "taskId": job["taskId"],
            "state": state,
            "podPhase": job.get("podPhase"),
            "reason": job.get("reason"),
            "exitCode": job.get("exitCode"),
            "startedAt": job.get("startedAt"),
            "finishedAt": job.get("finishedAt"),
        },
    }


class Reconciler:
    def __init__(self, cfg: Config, client: K8sTrainingClient,
                 http: Optional[requests.Session] = None):
        self.cfg = cfg
        self.client = client
        self.http = http or requests.Session()
        self._last: Dict[Tuple[str, int], str] = {}  # (taskId, attempt) -> reported state
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def reconcile_once(self) -> int:
        """Post every changed run once. Returns the number of reports sent."""
        sent = 0
        for job in self.client.list_managed_jobs():
            if not job.get("runId") or not job.get("callbackUrl"):
                continue  # not one of ours, or created without a callback
            key = (job["taskId"], job["attempt"])
            if self._last.get(key) == job["state"]:
                continue
            token = self.client.callback_token(job["taskId"])
            if not token:
                log.warning("no callback token for %s; skipping report", job["taskId"])
                continue
            ok = self._post(job["callbackUrl"], token, build_event(job))
            if ok:
                self._last[key] = job["state"]
                sent += 1
        return sent

    def _post(self, url: str, token: str, event: Dict[str, Any]) -> bool:
        try:
            r = self.http.post(url, json=event, timeout=10,
                               headers={"Authorization": f"Bearer {token}"})
            if r.status_code >= 300:
                log.warning("report %s rejected: HTTP %s", event["idempotencyKey"], r.status_code)
                return False
            return True
        except requests.RequestException as e:
            log.warning("report %s failed: %s", event["idempotencyKey"], e)
            return False

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.reconcile_once()
            except Exception:  # noqa: BLE001 - keep the loop alive
                log.exception("reconcile pass failed")
            self._stop.wait(self.cfg.reconcile_interval)

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="reconciler", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
