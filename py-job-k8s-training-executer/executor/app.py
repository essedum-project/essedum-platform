"""Flask app exposing training contract v1.

Paths match the contract in the MTaaS design:
  POST /training/runs
  GET  /training/runs/<taskId>/status
  POST /training/runs/<taskId>/stop
  GET  /training/runs/<taskId>/logs?follow&tail
  GET  /capacity
  GET  /health
"""
import logging
import os
from typing import Optional

from flask import Flask, Response, jsonify, request
from prometheus_client import CONTENT_TYPE_LATEST, Counter, generate_latest

from .auth import require_service_token
from .config import Config
from .jobspec import ValidationError
from .k8s import K8sTrainingClient, NotFound, load_kube_config
from .reconciler import Reconciler

log = logging.getLogger("essedum.training")
REQUESTS = Counter("essedum_training_executor_requests_total", "Contract requests", ["route", "code"])


def problem(status: int, title: str, detail: str = "", **extra):
    body = {"type": "about:blank", "title": title, "status": status, "detail": detail, **extra}
    resp = jsonify(body)
    resp.status_code = status
    resp.mimetype = "application/problem+json"
    return resp


def create_app(cfg: Optional[Config] = None, client: Optional[K8sTrainingClient] = None,
               start_reconciler: bool = True) -> Flask:
    cfg = cfg or Config.from_env()
    app = Flask(__name__)
    if client is None:
        load_kube_config(cfg.kubeconfig)
        client = K8sTrainingClient(cfg)
    app.config["TRAINING_CLIENT"] = client
    auth = require_service_token(cfg)

    @app.errorhandler(ValidationError)
    def _validation(e):
        return problem(400, "Invalid request", str(e))

    @app.post("/training/runs")
    @auth
    def create_run():
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return problem(400, "Invalid request", "JSON object body required")
        # Idempotent: re-submitting an existing attempt returns its taskId.
        task_id = client.create_run(body)
        REQUESTS.labels("create_run", "202").inc()
        return jsonify({"taskId": task_id}), 202

    @app.get("/training/runs/<task_id>/status")
    @auth
    def status(task_id):
        try:
            return jsonify(client.get_status(task_id))
        except NotFound:
            return problem(404, "Not found", task_id)

    @app.post("/training/runs/<task_id>/stop")
    @auth
    def stop(task_id):
        client.stop(task_id)
        return "", 202

    @app.get("/training/runs/<task_id>/logs")
    @auth
    def logs(task_id):
        follow = request.args.get("follow", "false").lower() == "true"
        tail = request.args.get("tail", type=int)
        try:
            gen = client.logs(task_id, tail=tail, follow=follow)
            first = next(gen, None)  # surface NotFound before streaming starts
        except NotFound:
            return problem(404, "Not found", task_id)

        def stream():
            if first is not None:
                yield first
            yield from gen

        return Response(stream(), mimetype="text/plain", direct_passthrough=True)

    @app.get("/capacity")
    @auth
    def capacity():
        return jsonify(client.capacity())

    @app.get("/health")
    def health():
        try:
            return jsonify(client.health())
        except Exception as e:  # noqa: BLE001 - report any cluster failure as DOWN
            log.warning("health check failed: %s", e)
            return jsonify({"kubernetesApi": "DOWN"}), 503

    @app.get("/metrics")
    def metrics():
        return Response(generate_latest(), mimetype=CONTENT_TYPE_LATEST)

    if start_reconciler:
        Reconciler(cfg, client).start()
    return app


if __name__ == "__main__":  # pragma: no cover - local dev only
    logging.basicConfig(level=logging.INFO)
    create_app().run(host="0.0.0.0", port=int(os.environ.get("PORT", "5010")))
