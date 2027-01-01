"""Sends run events to ICIP: POST <callback_url> with the envelope ICIP's RunEventIngestor expects.

- Auth: header X-Run-Token (the per-run token ICIP issued). ICIP accepts an event only with the matching token.
- Retries: 5xx and transport errors are retried with exponential backoff. 4xx is not retried (the request is wrong).
- Spool: when ICIP is unreachable after the retries, the event is appended to <workdir>/.essedum/events.jsonl.
  flush_spool() sends the spooled events in order and removes the ones ICIP accepted.
- Idempotency: every event has an idempotencyKey. ICIP ignores a repeat, so retries and spool replays are safe.
"""
import hashlib
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone

from essedum_train.context import Context

SPOOL_NAME = os.path.join(".essedum", "events.jsonl")


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def http_send(url, body, headers, timeout=10):
    """Default transport. Returns the HTTP status; raises OSError (URLError is a subclass) on transport failure."""
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    for k, v in headers.items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code


class EventClient:
    def __init__(self, ctx: Context, send=None, sleep=time.sleep, max_attempts=5, base_backoff=1.0):
        self.ctx = ctx
        self._send = send or http_send
        self._sleep = sleep
        self.max_attempts = max_attempts
        self.base_backoff = base_backoff
        self.spool_path = os.path.join(ctx.workdir, SPOOL_NAME)
        self._spool_lock = threading.Lock()  # the checkpoint upload thread and the main thread both post

    def envelope(self, event_type, payload, key=None):
        return {
            "type": event_type,
            "runId": self.ctx.run_id,
            "attempt": self.ctx.attempt,
            "ts": utc_now(),
            "idempotencyKey": key or f"{self.ctx.run_id}:{self.ctx.attempt}:{event_type.lower()}:{uuid.uuid4().hex}",
            "payload": payload,
        }

    def post(self, event_type, payload, key=None):
        """Send one event. Returns True when ICIP accepted it. Spools it and returns False when ICIP is unreachable."""
        body = self.envelope(event_type, payload, key)
        status = self._try_send(body)
        if status is None:
            self._spool(body)
            return False
        return 200 <= status < 300

    def lineage(self, from_kind, from_ref, to_kind, to_ref, relation):
        """Posts one LINEAGE edge {from:{kind,ref}, to:{kind,ref}, relation}. ICIP de-duplicates nodes and edges."""
        digest = hashlib.sha256(f"{from_kind}|{from_ref}|{relation}|{to_kind}|{to_ref}".encode("utf-8")).hexdigest()[:16]
        return self.post("LINEAGE", {"from": {"kind": from_kind, "ref": from_ref},
                                     "to": {"kind": to_kind, "ref": to_ref}, "relation": relation},
                         key=f"{self.ctx.run_id}:{self.ctx.attempt}:lineage:{digest}")

    def _try_send(self, body):
        """Returns the HTTP status, or None when every attempt failed with a transport error or 5xx."""
        headers = {"X-Run-Token": self.ctx.callback_token}
        for attempt in range(self.max_attempts):
            try:
                status = self._send(self.ctx.callback_url, body, headers)
            except OSError as exc:
                self._log(f"event {body['type']} transport error: {exc}")
                status = None
            if status is not None and status < 500:
                if status >= 400:
                    self._log(f"event {body['type']} rejected with {status}; not retried")
                return status
            if attempt + 1 < self.max_attempts:
                self._sleep(self.base_backoff * (2 ** attempt))
        return None

    def _spool(self, body):
        with self._spool_lock:
            os.makedirs(os.path.dirname(self.spool_path), exist_ok=True)
            with open(self.spool_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(body, sort_keys=True) + "\n")
        self._log(f"spooled event {body['type']} ({body['idempotencyKey']})")

    def flush_spool(self):
        """Replays spooled events in order. Returns the number still pending."""
        with self._spool_lock:
            if not os.path.exists(self.spool_path):
                return 0
            with open(self.spool_path, encoding="utf-8") as f:
                pending = [json.loads(line) for line in f if line.strip()]
            remaining = []
            for i, body in enumerate(pending):
                status = self._try_send(body)
                if status is None:
                    remaining = pending[i:]
                    break
                # 2xx: accepted. 4xx: a bad event would block the queue forever, so it is dropped with a log line.
            with open(self.spool_path, "w", encoding="utf-8") as f:
                for body in remaining:
                    f.write(json.dumps(body, sort_keys=True) + "\n")
            return len(remaining)

    @staticmethod
    def _log(message):
        print(f"[essedum-train] {message}", file=sys.stderr)
