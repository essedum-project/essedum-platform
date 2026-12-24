"""Kubernetes GPU training executor (training contract v1). Stateless: ICIP owns intent, K8s owns runtime."""
import hmac
import json
import logging
import os
import threading

from flask import Flask, Response, abort, jsonify, make_response, request, stream_with_context
from flask_swagger_ui import get_swaggerui_blueprint
from kubernetes.client.rest import ApiException

import config as C
import jobspec
from k8s_service import K8sService, NotFound

logging.basicConfig(level=logging.INFO, format="%(asctime)s : %(levelname)s : %(name)s : %(message)s")
log = logging.getLogger(__name__)

app = Flask(__name__)
_svc = None
_svc_lock = threading.Lock()


def svc() -> K8sService:
    global _svc
    with _svc_lock:
        if _svc is None:
            _svc = K8sService()
        return _svc


@app.after_request
def security_headers(resp):
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    return resp


@app.before_request
def auth():
    """Fail closed: every endpoint except /health and swagger needs `Authorization: Bearer <EXECUTOR_API_TOKEN>`.
    ICIP sends this from TRAINING_EXECUTOR_SERVICE_TOKEN (K8sGpuExecutorClient)."""
    if request.path == "/health" or request.path == "/swagger.json" or request.path.startswith("/swagger"):
        return None
    if C.AUTH_DISABLED:
        log.warning("EXECUTOR_AUTH_DISABLED is set: request %s %s is not authenticated", request.method, request.path)
        return None
    if not C.API_TOKEN:
        return jsonify(error="Executor API token is not configured"), 503
    supplied = request.headers.get("Authorization", "")
    if not supplied.startswith("Bearer ") or not hmac.compare_digest(supplied[len("Bearer "):], C.API_TOKEN):
        return jsonify(error="Unauthorized"), 401


def _task_id(task_id):
    import re
    if not re.fullmatch(r"tr-[0-9a-f]{8}-a\d{1,2}", task_id):
        abort(400)
    return task_id


@app.errorhandler(400)
def _400(e):
    return make_response(jsonify(error="Bad Request - Missing or invalid parameters"), 400)


@app.errorhandler(404)
def _404(e):
    return make_response(jsonify(error="Not found - The requested resource does not exists"), 404)


@app.errorhandler(NotFound)
def _nf(e):
    return make_response(jsonify(error="Not found", detail=str(e)), 404)


@app.errorhandler(ApiException)
def _k8s(e):
    log.error("kubernetes API error %s: %s", e.status, e.reason)
    code = 503 if (e.status or 500) >= 500 else 502
    return make_response(jsonify(error="Kubernetes API error", status=e.status, reason=e.reason), code)


# ---- training contract v1 ------------------------------------------------
@app.route("/training/runs", methods=["POST"])
def create_run():
    try:
        req = jobspec.validate(request.get_json(silent=True))
    except jobspec.ValidationError as e:
        return jsonify(error=str(e)), 422
    result = svc().create_run(req)
    return jsonify(taskId=result["taskId"]), 201 if result["created"] else 200


@app.route("/training/runs", methods=["GET"])
def list_runs():
    return jsonify(tasks=svc().list_tasks())


@app.route("/training/runs/<task_id>/status", methods=["GET"])
def run_status(task_id):
    return jsonify(svc().status(_task_id(task_id)))


@app.route("/training/runs/<task_id>/stop", methods=["POST"])
def run_stop(task_id):
    svc().stop(_task_id(task_id))
    return jsonify(taskId=task_id, state="CANCELLED"), 202


@app.route("/training/runs/<task_id>/logs", methods=["GET"])
def run_logs(task_id):
    follow = request.args.get("follow", "false").lower() in ("1", "true", "yes")
    tail = request.args.get("tail")
    if tail is not None and not (tail.isdigit() and int(tail) <= 100000):
        abort(400)
    stream = svc().log_stream(_task_id(task_id), follow, int(tail) if tail else None)
    return Response(stream_with_context(stream), mimetype="text/plain",
                    headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"})


@app.route("/capacity", methods=["GET"])
def capacity():
    return jsonify(svc().capacity())


@app.route("/cluster/info", methods=["GET"])
def cluster_info():
    return jsonify(svc().cluster_info())


@app.route("/health", methods=["GET"])
def health():
    h = svc().health()
    return jsonify(h), 200 if h["ok"] else 503


# ---- swagger ---------------------------------------------------------------
app.register_blueprint(get_swaggerui_blueprint("/swagger", "/swagger.json",
                       config={"app_name": "K8s Training Executer API"}), url_prefix="/swagger")


@app.route("/swagger.json")
def swagger_json():
    with open(os.path.join(os.path.dirname(__file__), "swagger_json.json")) as f:
        return jsonify(json.load(f))


if __name__ == "__main__":
    app.run(debug=False, host="0.0.0.0", port=C.PORT, threaded=True)
