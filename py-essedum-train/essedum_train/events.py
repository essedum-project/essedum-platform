"""Event delivery to ICIP: retry with exponential backoff, spool to disk when unreachable.

Every event carries an idempotencyKey, so replaying a spooled event is always safe.
"""
import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional

import requests

log = logging.getLogger("essedum_train.events")
ACCEPTED = {200, 201, 202, 204, 409}  # 409: already recorded, so a replay is fine


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class EventSink:
    def __init__(self, run_id: str, attempt: int, url: Optional[str] = None,
                 token: Optional[str] = None, spool_path: Optional[str] = None,
                 http: Any = None, sleep: Callable[[float], None] = time.sleep,
                 retries: int = 4, base_delay: float = 1.0, timeout: float = 10.0):
        self.run_id = run_id
        self.attempt = int(attempt)
        self.url = url
        self.token = token
        self.spool_path = spool_path
        self._http = http or requests.Session()
        self._sleep = sleep
        self.retries = retries
        self.base_delay = base_delay
        self.timeout = timeout
        self._lock = threading.RLock()
        self._seq = 0

    def key(self, kind: str, suffix: Any) -> str:
        return f"{self.run_id}:{self.attempt}:{kind}:{suffix}"

    def next_seq(self) -> int:
        with self._lock:
            self._seq += 1
            return self._seq

    def post(self, type_: str, payload: Dict[str, Any], key: Optional[str] = None) -> bool:
        """Send one event. Returns True when ICIP accepted it; otherwise it is spooled."""
        env = {
            "type": type_,
            "runId": self.run_id,
            "attempt": self.attempt,
            "ts": utc_now(),
            "idempotencyKey": key or self.key(type_.lower(), self.next_seq()),
            "payload": payload,
        }
        if not self.url:
            self._spool(env)
            return False
        for i in range(self.retries + 1):
            status = self._try_send(env)
            if status == "ok":
                return True
            if status == "drop":
                return False
            if i < self.retries:
                self._sleep(self.base_delay * (2 ** i))
        self._spool(env)
        return False

    def drain(self) -> int:
        """Re-send spooled events. Returns how many were delivered."""
        if not self.url or not self.spool_path or not os.path.exists(self.spool_path):
            return 0
        sent = 0
        with self._lock:
            with open(self.spool_path, encoding="utf-8") as f:
                lines = [line for line in f if line.strip()]
            remaining = []
            for line in lines:
                try:
                    env = json.loads(line)
                except ValueError:
                    log.error("dropping unreadable spool line")
                    continue
                status = self._try_send(env)
                if status == "retry":
                    remaining.append(line if line.endswith("\n") else line + "\n")
                else:
                    sent += 1
            tmp = self.spool_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.writelines(remaining)
            os.replace(tmp, self.spool_path)
        return sent

    def _try_send(self, env: Dict[str, Any]) -> str:
        """Returns 'ok', 'retry' (transient) or 'drop' (rejected, will never succeed)."""
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        try:
            r = self._http.post(self.url, json=env, headers=headers, timeout=self.timeout)
        except requests.RequestException as exc:
            log.warning("event %s not delivered: %s", env["idempotencyKey"], exc)
            return "retry"
        if r.status_code in ACCEPTED:
            return "ok"
        if r.status_code >= 500 or r.status_code == 429:
            return "retry"
        log.error("event %s rejected: HTTP %s", env["idempotencyKey"], r.status_code)
        return "drop"

    def _spool(self, env: Dict[str, Any]) -> None:
        if not self.spool_path:
            log.error("event %s lost: no spool path configured", env["idempotencyKey"])
            return
        with self._lock:
            os.makedirs(os.path.dirname(self.spool_path) or ".", exist_ok=True)
            with open(self.spool_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(env, sort_keys=True) + "\n")
