import eventlet
eventlet.monkey_patch()
import eventlet.tpool

import os
import boto3
import subprocess
import shutil
import random
import string
from datetime import datetime
from flask import Flask, request, jsonify
from flask_socketio import SocketIO, emit
import json, base64, requests

DEPLOY_MODE = os.getenv("DEPLOY_MODE", "kubernetes")  # "kubernetes" or "docker"
DOCKER_NETWORK = os.getenv("DOCKER_NETWORK", "docker_default")
ACR_REGISTRY = os.getenv("ACR_REGISTRY", "")  # e.g. myregistry.azurecr.io

if DEPLOY_MODE == "kubernetes":
    from kubernetes import client, config
else:
    import docker as docker_lib

app = Flask(__name__)
#socketio = SocketIO(app, cors_allowed_origins="*", async_mode="eventlet", ping_interval=25, ping_timeout=60,)
socketio = SocketIO(
    app,
    cors_allowed_origins="*",
    async_mode="eventlet",
    ping_interval=25,
    ping_timeout=300,
    logger=True,
    engineio_logger=True
)



DOWNLOAD_DIR = "/tmp/downloads"
EXTRACT_DIR = "/tmp/source_code"
BUILDKIT_ADDR = os.getenv("BUILDKIT_ADDR", "tcp://buildkitd:1234")

os.makedirs(DOWNLOAD_DIR, exist_ok=True)
os.makedirs(EXTRACT_DIR, exist_ok=True)


def iso_utc_now():
    return subprocess.check_output(
        ["date", "-u", "+%Y-%m-%dT%H:%M:%SZ"], text=True
    ).strip()


def log_to_client(message, step="info"):
    socketio.emit(
        "pipeline_update", {"step": step, "message": message, "timestamp": iso_utc_now()}
    )


# REST API endpoint for deleting deployments
@app.route('/api/delete-deployment', methods=['POST', 'DELETE'])
def delete_deployment_rest():
    """
    REST API endpoint to delete a deployment, service, and associated secrets.
    Expected JSON body:
    {
      "deployment_name": "runner-service",
      "namespace": "aipns"   # optional, defaults to "aipns"
    }
    """
    try:
        data = request.get_json()
        deploy_name = data.get("deployment_name")
        target_namespace = data.get("namespace", "aipns")

        if not deploy_name:
            return jsonify({"status": "ERROR", "message": "deployment_name is required"}), 400

        # Sanitize deployment name to match what was used during creation
        import re
        deploy_name = deploy_name.lower()
        deploy_name = re.sub(r'[^a-z0-9-]', '-', deploy_name)
        if deploy_name[0].isdigit() or deploy_name[0] == '-':
            deploy_name = 'app-' + deploy_name
        deploy_name = re.sub(r'-+', '-', deploy_name)
        deploy_name = deploy_name.strip('-')

        if DEPLOY_MODE == "docker":
            # ── Docker: stop and remove the container ──
            docker_client = docker_lib.from_env()
            deletion_results = {"container": False}
            errors = []

            try:
                container = docker_client.containers.get(deploy_name)
                container.stop(timeout=10)
                container.remove()
                deletion_results["container"] = True
            except docker_lib.errors.NotFound:
                pass
            except Exception as e:
                errors.append(f"Container deletion error: {str(e)}")

            if errors:
                return jsonify({
                    "status": "PARTIAL",
                    "deployment_name": deploy_name,
                    "deleted": deletion_results,
                    "errors": errors,
                    "message": "Errors occurred during deletion"
                }), 207
            elif deletion_results["container"]:
                return jsonify({
                    "status": "SUCCESS",
                    "deployment_name": deploy_name,
                    "deleted": deletion_results,
                    "message": f"Successfully deleted container {deploy_name}"
                }), 200
            else:
                return jsonify({
                    "status": "NOT_FOUND",
                    "deployment_name": deploy_name,
                    "message": f"No container found for {deploy_name}"
                }), 404

        else:
            # ── Kubernetes: delete deployment, service, and secret ──
            # Load Kubernetes config
            try:
                config.load_incluster_config()
            except Exception:
                config.load_kube_config()

            k8s_apps = client.AppsV1Api()
            k8s_core = client.CoreV1Api()

            deletion_results = {
                "deployment": False,
                "service": False,
                "secret": False
            }
            errors = []

            # Delete Deployment
            try:
                k8s_apps.delete_namespaced_deployment(
                    name=deploy_name,
                    namespace=target_namespace,
                    body=client.V1DeleteOptions(propagation_policy='Foreground')
                )
                deletion_results["deployment"] = True
            except client.exceptions.ApiException as e:
                if e.status != 404:
                    errors.append(f"Deployment deletion error: {str(e)}")

            # Delete Service
            try:
                k8s_core.delete_namespaced_service(
                    name=deploy_name,
                    namespace=target_namespace
                )
                deletion_results["service"] = True
            except client.exceptions.ApiException as e:
                if e.status != 404:
                    errors.append(f"Service deletion error: {str(e)}")

            # Delete associated Secret
            secret_name = f"{deploy_name}-secrets"
            try:
                k8s_core.delete_namespaced_secret(
                    name=secret_name,
                    namespace=target_namespace
                )
                deletion_results["secret"] = True
            except client.exceptions.ApiException as e:
                if e.status != 404:
                    errors.append(f"Secret deletion error: {str(e)}")

            # Determine response
            if errors:
                return jsonify({
                    "status": "PARTIAL",
                    "deployment_name": deploy_name,
                    "namespace": target_namespace,
                    "deleted": deletion_results,
                    "errors": errors,
                    "message": "Some resources were deleted, but errors occurred"
                }), 207  # Multi-Status
            elif deletion_results["deployment"] or deletion_results["service"]:
                return jsonify({
                    "status": "SUCCESS",
                    "deployment_name": deploy_name,
                    "namespace": target_namespace,
                    "deleted": deletion_results,
                    "message": f"Successfully deleted resources for {deploy_name}"
                }), 200
            else:
                return jsonify({
                    "status": "NOT_FOUND",
                    "deployment_name": deploy_name,
                    "namespace": target_namespace,
                    "message": f"No resources found for {deploy_name}"
                }), 404

    except Exception as e:
        return jsonify({
            "status": "ERROR",
            "message": f"Deletion failed: {str(e)}"
        }), 500


# Health check endpoint
@app.route('/health', methods=['GET'])
def health_check():
    return jsonify({"status": "healthy", "service": "builder-service"}), 200


# List deployments endpoint
@app.route('/api/list-deployments', methods=['GET'])
def list_deployments_rest():
    """
    REST API endpoint to list all deployments in a namespace.
    Query parameters:
    - namespace: optional, defaults to "aipns"
    """
    try:
        target_namespace = request.args.get("namespace", "aipns")

        if DEPLOY_MODE == "docker":
            # ── Docker: list containers managed by adk-builder ──
            docker_client = docker_lib.from_env()
            containers = docker_client.containers.list(
                all=True,
                filters={"label": "managed-by=adk-builder"}
            )

            result = []
            for c in containers:
                # Determine host port
                port_bindings = c.ports.get("5000/tcp") or [{}]
                host_port = port_bindings[0].get("HostPort", "N/A") if port_bindings and port_bindings[0] else "N/A"
                image_name = c.image.tags[0] if c.image.tags else str(c.image.id)[:20]

                result.append({
                    "name": c.name,
                    "namespace": "docker",
                    "replicas": 1,
                    "ready_replicas": 1 if c.status == "running" else 0,
                    "available_replicas": 1 if c.status == "running" else 0,
                    "unavailable_replicas": 0 if c.status == "running" else 1,
                    "image": image_name,
                    "created_at": c.attrs.get("Created", ""),
                    "service_exists": True,
                    "service_url": f"http://localhost:{host_port}" if host_port != "N/A" else None,
                    "internal_url": f"http://{c.name}:5000",
                    "secret_exists": False,
                    "status": "Ready" if c.status == "running" else c.status
                })

            return jsonify({
                "status": "SUCCESS",
                "namespace": "docker",
                "deployments": result,
                "count": len(result)
            }), 200

        else:
            # ── Kubernetes: list deployments in namespace ──
            # Load Kubernetes config
            try:
                config.load_incluster_config()
            except Exception:
                config.load_kube_config()

            k8s_apps = client.AppsV1Api()
            k8s_core = client.CoreV1Api()

            # List all deployments in namespace
            deployments = k8s_apps.list_namespaced_deployment(namespace=target_namespace)

            result = []
            for dep in deployments.items:
                # Get associated service if exists
                service_exists = False
                service_url = None
                try:
                    svc = k8s_core.read_namespaced_service(name=dep.metadata.name, namespace=target_namespace)
                    service_exists = True
                    service_url = f"http://{dep.metadata.name}.{target_namespace}.svc.cluster.local"
                except client.exceptions.ApiException:
                    pass

                # Check for associated secret
                secret_name = f"{dep.metadata.name}-secrets"
                secret_exists = False
                try:
                    k8s_core.read_namespaced_secret(name=secret_name, namespace=target_namespace)
                    secret_exists = True
                except client.exceptions.ApiException:
                    pass

                result.append({
                    "name": dep.metadata.name,
                    "namespace": dep.metadata.namespace,
                    "replicas": dep.status.replicas or 0,
                    "ready_replicas": dep.status.ready_replicas or 0,
                    "available_replicas": dep.status.available_replicas or 0,
                    "unavailable_replicas": dep.status.unavailable_replicas or 0,
                    "image": dep.spec.template.spec.containers[0].image if dep.spec.template.spec.containers else None,
                    "created_at": dep.metadata.creation_timestamp.isoformat() if dep.metadata.creation_timestamp else None,
                    "service_exists": service_exists,
                    "service_url": service_url,
                    "secret_exists": secret_exists,
                    "status": "Ready" if (dep.status.ready_replicas or 0) == (dep.status.replicas or 0) and (dep.status.replicas or 0) > 0 else "Not Ready"
                })

            return jsonify({
                "status": "SUCCESS",
                "namespace": target_namespace,
                "deployments": result,
                "count": len(result)
            }), 200

    except Exception as e:
        return jsonify({
            "status": "ERROR",
            "message": f"Failed to list deployments: {str(e)}"
        }), 500


@socketio.on("connect")
def handle_connect():
    print("Client connected")
    emit("connection_response", {"data": "Connected to Builder service"})


@socketio.on("disconnect")
def handle_disconnect():
    print("Client disconnected")


@socketio.on("delete_deployment")
def handle_delete_deployment(data):
    """
    Delete a deployment, service, and associated secrets.
    Expected JSON 'data':
    {
      "deployment_name": "runner-service",
      "namespace": "aipns"   # optional, defaults to "aipns"
    }
    """
    try:
        deploy_name = data.get("deployment_name")
        target_namespace = data.get("namespace", "aipns")

        if not deploy_name:
            error_msg = "deployment_name is required"
            log_to_client(error_msg, step="ERROR")
            socketio.emit("delete_status", {"status": "ERROR", "message": error_msg})
            return

        # Sanitize deployment name to match what was used during creation
        import re
        deploy_name = deploy_name.lower()
        deploy_name = re.sub(r'[^a-z0-9-]', '-', deploy_name)
        if deploy_name[0].isdigit() or deploy_name[0] == '-':
            deploy_name = 'app-' + deploy_name
        deploy_name = re.sub(r'-+', '-', deploy_name)
        deploy_name = deploy_name.strip('-')

        log_to_client(f"Starting deletion of {deploy_name}...", step="DELETE_INIT")

        if DEPLOY_MODE == "docker":
            # ── Docker: stop and remove the container ──
            docker_client = docker_lib.from_env()
            deletion_results = {"container": False}

            try:
                container = docker_client.containers.get(deploy_name)
                container.stop(timeout=10)
                container.remove()
                deletion_results["container"] = True
                log_to_client(f"✓ Container '{deploy_name}' stopped and removed", step="DELETE")
            except docker_lib.errors.NotFound:
                log_to_client(f"⚠ Container '{deploy_name}' not found (already deleted?)", step="DELETE")
            except Exception as e:
                log_to_client(f"✗ Failed to delete container: {str(e)}", step="DELETE_ERROR")

            if deletion_results["container"]:
                log_to_client(f"Deletion completed for {deploy_name}", step="DELETE_COMPLETE")
                socketio.emit("delete_status", {
                    "status": "SUCCESS",
                    "deployment_name": deploy_name,
                    "deleted": deletion_results,
                    "message": f"Successfully deleted container {deploy_name}"
                })
            else:
                log_to_client(f"No container found to delete for {deploy_name}", step="DELETE_COMPLETE")
                socketio.emit("delete_status", {
                    "status": "NOT_FOUND",
                    "deployment_name": deploy_name,
                    "message": f"No container found for {deploy_name}"
                })

        else:
            # ── Kubernetes: delete deployment, service, and secret ──
            # Load Kubernetes config
            try:
                config.load_incluster_config()
            except Exception:
                config.load_kube_config()

            k8s_apps = client.AppsV1Api()
            k8s_core = client.CoreV1Api()

            deletion_results = {
                "deployment": False,
                "service": False,
                "secret": False
            }

            # Delete Deployment
            try:
                k8s_apps.delete_namespaced_deployment(
                    name=deploy_name,
                    namespace=target_namespace,
                    body=client.V1DeleteOptions(propagation_policy='Foreground')
                )
                deletion_results["deployment"] = True
                log_to_client(f"✓ Deployment '{deploy_name}' deleted successfully", step="DELETE")
            except client.exceptions.ApiException as e:
                if e.status == 404:
                    log_to_client(f"⚠ Deployment '{deploy_name}' not found (already deleted?)", step="DELETE")
                else:
                    log_to_client(f"✗ Failed to delete deployment: {str(e)}", step="DELETE_ERROR")

            # Delete Service
            try:
                k8s_core.delete_namespaced_service(
                    name=deploy_name,
                    namespace=target_namespace
                )
                deletion_results["service"] = True
                log_to_client(f"✓ Service '{deploy_name}' deleted successfully", step="DELETE")
            except client.exceptions.ApiException as e:
                if e.status == 404:
                    log_to_client(f"⚠ Service '{deploy_name}' not found (already deleted?)", step="DELETE")
                else:
                    log_to_client(f"✗ Failed to delete service: {str(e)}", step="DELETE_ERROR")

            # Delete associated Secret (if exists)
            secret_name = f"{deploy_name}-secrets"
            try:
                k8s_core.delete_namespaced_secret(
                    name=secret_name,
                    namespace=target_namespace
                )
                deletion_results["secret"] = True
                log_to_client(f"✓ Secret '{secret_name}' deleted successfully", step="DELETE")
            except client.exceptions.ApiException as e:
                if e.status == 404:
                    log_to_client(f"⚠ Secret '{secret_name}' not found (no secrets to clean up)", step="DELETE")
                else:
                    log_to_client(f"✗ Failed to delete secret: {str(e)}", step="DELETE_ERROR")

            # Send final status
            if deletion_results["deployment"] or deletion_results["service"]:
                log_to_client(f"Deletion completed for {deploy_name}", step="DELETE_COMPLETE")
                socketio.emit("delete_status", {
                    "status": "SUCCESS",
                    "deployment_name": deploy_name,
                    "namespace": target_namespace,
                    "deleted": deletion_results,
                    "message": f"Successfully deleted resources for {deploy_name}"
                })
            else:
                log_to_client(f"No resources found to delete for {deploy_name}", step="DELETE_COMPLETE")
                socketio.emit("delete_status", {
                    "status": "NOT_FOUND",
                    "deployment_name": deploy_name,
                    "namespace": target_namespace,
                    "message": f"No resources found for {deploy_name}"
                })

    except Exception as e:
        error_msg = f"Deletion failed: {str(e)}"
        log_to_client(error_msg, step="DELETE_ERROR")
        socketio.emit("delete_status", {"status": "ERROR", "message": error_msg})


@socketio.on("start_pipeline")
def handle_pipeline_trigger(data):
    """
    Expected JSON 'data':
    {
      "minio_endpoint": "...", "access_key": "...", "secret_key": "...",
      "bucket_name": "...", "file_path": "...",
      "target_image_tag": "<ACR_REGISTRY>/app:v1",
      "deployment_name": "runner-service",
      "namespace": "aipns"   # optional
    }
    """
    try:
        log_to_client("Pipeline Triggered. Validating inputs...", step="INIT")

        # 1) CLEANUP
        if os.path.exists(EXTRACT_DIR):
            shutil.rmtree(EXTRACT_DIR)
        os.makedirs(EXTRACT_DIR, exist_ok=True)

        # 2) DOWNLOAD (S3/MinIO)
        # Resolve MinIO endpoint: env var > env var alias > payload fallback
        minio_endpoint = (
            os.getenv("MINIO_ENDPOINT")
            or os.getenv("MINIO_SERVER_URL")
            or data.get("minio_endpoint")
        )
        if not minio_endpoint:
            raise Exception("MINIO_ENDPOINT is not configured. Set the MINIO_ENDPOINT environment variable.")

        # Resolve credentials: AWS env vars > MinIO-specific env vars
        access_key = os.getenv("AWS_ACCESS_KEY_ID") or os.getenv("MINIO_ACCESS_KEY") or os.getenv("MINIO_ROOT_USER")
        secret_key = os.getenv("AWS_SECRET_ACCESS_KEY") or os.getenv("MINIO_SECRET_KEY") or os.getenv("MINIO_ROOT_PASSWORD")

        log_to_client(
            f"Downloading {data['file_path']} from {minio_endpoint}",
            step="DOWNLOAD",
        )
        s3 = boto3.client(
            "s3",
            endpoint_url=minio_endpoint,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name=os.getenv("AWS_REGION", "us-east-1"),
        )
        local_zip = os.path.join(DOWNLOAD_DIR, "source.zip")
        s3.download_file(data["bucket_name"], data["file_path"], local_zip)
        log_to_client("Download complete.", step="DOWNLOAD")
        #suffix = ''.join(random.choices(string.ascii_lowercase, k=5))
        deploy_name = data["deployment_name"]
        cname = data.get("cname", deploy_name)   # original pipeline name before sanitization
        # Where the source zip lives in MinIO; the icip-service monitor reads these to register the model's path.
        source_annotations = {
            "essedum.io/source-bucket": data["bucket_name"],
            "essedum.io/source-file": data["file_path"],
        }
        # Sanitize deployment name to meet Kubernetes DNS-1035 requirements:
        # - Must start with alphabetic character
        # - Only lowercase alphanumeric and hyphens
        # - End with alphanumeric character
        import re
        deploy_name = deploy_name.lower()
        deploy_name = re.sub(r'[^a-z0-9-]', '-', deploy_name)  # Replace invalid chars with hyphen
        if deploy_name[0].isdigit() or deploy_name[0] == '-':
            deploy_name = 'app-' + deploy_name  # Prepend 'app-' if starts with digit or hyphen
        deploy_name = re.sub(r'-+', '-', deploy_name)  # Remove consecutive hyphens
        deploy_name = deploy_name.strip('-')  # Remove leading/trailing hyphens

        target_namespace = data.get("namespace", "aipns")


        uniq_tag  = datetime.utcnow().strftime("%Y%m%d-%H%M%S")

        if DEPLOY_MODE == "docker":
            # In Docker mode, no registry needed — use local image name
            image_tag = f"{deploy_name}:v1-{uniq_tag}"
        else:
            base_repo = data["target_image_tag"].rsplit(":", 1)[0]
            # Normalize the registry to the configured ACR. The client-supplied
            # target_image_tag can carry a stale local/NodePort registry that is
            # unreachable from the cluster, so replace the host outright rather
            # than matching against a fixed allowlist.
            if ACR_REGISTRY and "/" in base_repo:
                base_repo = f"{ACR_REGISTRY}/{base_repo.rsplit('/', 1)[1]}"
            # Use the already-sanitized deploy_name as the image name to avoid invalid reference format
            # (e.g. if target_image_tag contains a leading dash from an unsanitized alias)
            registry = base_repo.rsplit("/", 1)[0]  # e.g., myregistry.azurecr.io
            image_tag = f"{registry}/{deploy_name}:v1-{uniq_tag}"


        # 3) UNZIP
        log_to_client("Extracting code...", step="EXTRACT")
        subprocess.run(["unzip", "-o", local_zip, "-d", EXTRACT_DIR], check=True)


        # 4) DETECT PROJECT ROOT
        build_context_path = EXTRACT_DIR
        dockerfile_exists = False
        for root, _, files in os.walk(EXTRACT_DIR):
            if "Dockerfile" in files:
                build_context_path = root
                dockerfile_exists = True
                break

        if not dockerfile_exists:
            req_path = None
            for root, _, files in os.walk(EXTRACT_DIR):
                if "requirements.txt" in files:
                    req_path = root
                    break
            if not req_path:
                raise Exception("Dockerfile and requirements.txt missing; cannot proceed.")
            build_context_path = req_path
            fallback_dockerfile = "/opt/fallback/Dockerfile"
            if os.path.exists(fallback_dockerfile):
                shutil.copy(fallback_dockerfile, os.path.join(build_context_path, "Dockerfile"))
                log_to_client("Dockerfile missing; fallback applied.", step="PREP")
            else:
                raise Exception("Fallback Dockerfile not found in /opt/fallback.")


        log_to_client(f"Project root detected at {build_context_path}", step="PREP")

        # Fix Dockerfile CMD if it references a missing entry point file
        fix_dockerfile_cmd(build_context_path)

        # Detect the app port from EXPOSE or common Python patterns
        app_port = detect_app_port(build_context_path)

        # 5) --- HANDLE SECRETS / ENV ---
        env_file_path = os.path.join(build_context_path, ".env")
        secret_name = f"{deploy_name}-secrets"

        # Build merged dict from payload env_vars and secrets
        payload_env_vars = {
            item["name"]: item["value"]
            for item in data.get("env_vars", []) or []
            if item.get("name")
        }
        payload_secrets = {
            item["name"]: item["value"]
            for item in data.get("secrets", []) or []
            if item.get("name")
        }
        extra_vars = {**payload_env_vars, **payload_secrets}

        if DEPLOY_MODE == "docker":
            # ── Docker deployment path ──

            # Parse .env into a dict (no K8s Secret needed), then merge pipeline vars
            env_dict = {}
            if os.path.exists(env_file_path):
                log_to_client("Found .env file. Parsing environment variables...", step="SECRET")
                env_dict = parse_env_file(env_file_path)
                if env_dict:
                    log_to_client(f"Parsed {len(env_dict)} environment variables.", step="SECRET")

            # Pipeline-defined vars override .env file values
            if extra_vars:
                env_dict.update(extra_vars)
                log_to_client(f"Merged {len(extra_vars)} pipeline-defined var(s) into container environment.", step="SECRET")

            # 6) BUILD (Docker via subprocess to avoid blocking eventlet)
            log_to_client(f"Building Docker image {image_tag}...", step="BUILD")

            build_cmd = [
                "docker", "build",
                "-t", image_tag,
                "--rm",
                "--no-cache",
                build_context_path
            ]

            process = subprocess.Popen(
                build_cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0
            )

            while True:
                line = eventlet.tpool.execute(process.stdout.readline)
                if not line:  # EOF
                    break
                decoded = line.decode("utf-8", errors="replace").rstrip()
                if decoded:
                    socketio.emit("build_log", {"log": decoded})
                eventlet.sleep(0)  # yield to eventlet so pings are processed

            process.stdout.close()
            return_code = eventlet.tpool.execute(process.wait)

            if return_code != 0:
                raise Exception("Docker build failed. Check build logs.")

            log_to_client("Docker image built successfully.", step="BUILD")

            # 7) DEPLOY (Docker container)
            docker_client = docker_lib.from_env()
            log_to_client(
                f"Deploying {image_tag} as container {deploy_name}...",
                step="DEPLOY",
            )

            # Remove existing container if present
            try:
                old_container = docker_client.containers.get(deploy_name)
                log_to_client(f"Container {deploy_name} exists. Stopping and removing...", step="DEPLOY")
                old_container.stop(timeout=10)
                old_container.remove()
            except docker_lib.errors.NotFound:
                pass

            run_kwargs = create_docker_run_config(deploy_name, image_tag, env_dict)
            container = docker_client.containers.run(**run_kwargs)
            log_to_client("Container started.", step="DEPLOY")

            # Connect to default network so frontend/nginx can reach the agent
            try:
                default_network = docker_client.networks.get("docker_default")
                default_network.connect(container)
                log_to_client("Connected container to docker_default network.", step="DEPLOY")
            except Exception as net_err:
                log_to_client(f"Warning: Could not connect to docker_default network: {net_err}", step="DEPLOY")

            ok = wait_for_container_ready(docker_client, deploy_name, 180)
            if not ok:
                raise Exception("Container did not become running within timeout")

            # Construct URLs
            container.reload()
            port_bindings = container.ports.get("5000/tcp") or [{}]
            host_port = port_bindings[0].get("HostPort", "N/A") if port_bindings and port_bindings[0] else "N/A"
            internal_url = f"http://{deploy_name}:5000"
            external_url = f"http://localhost:{host_port}"

            log_to_client(f"Container deployed. Internal: {internal_url}, External: {external_url}", step="COMPLETE")

            emit('pipeline_status', {
                'status': 'SUCCESS',
                'url': internal_url,
                'external_url': external_url,
                'message': 'App accessible via Docker network'
            })

        else:
            # ── Kubernetes deployment path ──
            has_secrets = False

            try:
                config.load_incluster_config()
            except Exception:
                config.load_kube_config()

            k8s_core = client.CoreV1Api()

            # Check if .env exists in the root of extracted code
            if os.path.exists(env_file_path):
                log_to_client(f"Found .env file. Creating Secret {secret_name}...", step="SECRET")
                secret_obj = create_env_secret(secret_name, target_namespace, env_file_path=env_file_path, extra_vars=extra_vars)
            elif extra_vars:
                log_to_client(f"No .env file found, using pipeline-defined vars. Creating Secret {secret_name}...", step="SECRET")
                secret_obj = create_env_secret(secret_name, target_namespace, extra_vars=extra_vars)
            else:
                secret_obj = None

            if secret_obj:
                try:
                    # Upsert Logic for Secret
                    k8s_core.delete_namespaced_secret(name=secret_name, namespace=target_namespace)
                except Exception:
                    pass  # Ignore if it didn't exist

                k8s_core.create_namespaced_secret(namespace=target_namespace, body=secret_obj)
                has_secrets = True
                log_to_client(f"Secret created successfully with {len(extra_vars)} pipeline var(s).", step="SECRET")

            if not has_secrets:
                # Fallback order: explicit 'secret_name' from client payload -> "{deploy_name}-secrets" -> "adk-global-secrets"
                # "adk-global-secrets" provides default LiteLLM routing (VLLM_URL/VLLM_API_KEY/VLLM_MODEL_NAME)
                # so every pipeline gets Langfuse tracing + the Salus guardrail for free via LiteLLM,
                # without each pipeline needing its own LLM secret.
                fallback_candidates = [
                    data.get("secret_name"),
                    secret_name,
                    "adk-global-secrets",
                ]
                fallback_secret = find_existing_secret(k8s_core, target_namespace, fallback_candidates)

            # 6) BUILD & PUSH (BuildKit)
            log_to_client(f"Starting BuildKit for {image_tag}...", step="BUILD")

            cmd = [
                "buildctl",
                "--addr",
                BUILDKIT_ADDR,
                "build",
                "--frontend",
                "dockerfile.v0",
                "--local",
                f"context={build_context_path}",
                "--local",
                f"dockerfile={build_context_path}",
                "--output",
                f"type=image,name={image_tag},push=true",
                "--no-cache",
            ]

            process = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0
            )

            while True:
                line = eventlet.tpool.execute(process.stdout.readline)
                if not line:  # EOF
                    break
                decoded = line.decode("utf-8", errors="replace").rstrip()
                if decoded:
                    socketio.emit("build_log", {"log": decoded})
                eventlet.sleep(0)  # yield to eventlet so pings are processed

            process.stdout.close()
            return_code = eventlet.tpool.execute(process.wait)

            if return_code != 0:
                raise Exception("Buildctl failed. Check build logs.")

            log_to_client("Build and Push to ACR Registry Successful", step="BUILD")

            # 7) DEPLOY TO K8S
            secret_to_use = secret_name if has_secrets else fallback_secret

            log_to_client(
                f"Deploying {image_tag} to {deploy_name} in {target_namespace}...",
                step="DEPLOY",
            )

            k8s_apps = client.AppsV1Api()

            try:
                # If it exists, PATCH — but guard against Terminating objects:
                # a deployment being deleted is still returned by read but will
                # disappear moments later, causing wait_for_deployment_ready to 404.
                existing = k8s_apps.read_namespaced_deployment(
                    name=deploy_name, namespace=target_namespace
                )
                if existing.metadata.deletion_timestamp:
                    # Still Terminating: creating now would fail with 409
                    # AlreadyExists, so block until it is really gone.
                    log_to_client(
                        "Existing deployment is terminating; waiting for cleanup...", step="DEPLOY"
                    )
                    if not wait_for_deployment_absent(
                        k8s_apps, deploy_name, target_namespace, 180
                    ):
                        raise Exception(
                            f"Timed out waiting for the previous '{deploy_name}' deployment to be deleted"
                        )
                    raise client.exceptions.ApiException(status=404, reason="Terminating")
                log_to_client("Deployment exists. Updating image...", step="DEPLOY")
                patch = {
                    "metadata": {"annotations": source_annotations},
                    "spec": {
                        "template": {
                            "spec": {
                                "containers": [{"name": "app-container", "image": image_tag}]
                            }
                        }
                    }
                }
                k8s_apps.patch_namespaced_deployment(
                    name=deploy_name, namespace=target_namespace, body=patch
                )
                log_to_client("Update successful.", step="COMPLETE")
            except client.exceptions.ApiException as e:
                if e.status == 404:
                    log_to_client(
                        "Deployment not found. Creating new deployment...", step="DEPLOY"
                    )
                    deployment_obj = create_deployment_object(
                        deploy_name, image_tag, target_namespace, secret_to_use, app_port, cname=cname,
                        source_annotations=source_annotations
                    )
                    try:
                        k8s_apps.create_namespaced_deployment(
                            namespace=target_namespace, body=deployment_obj
                        )
                    except client.exceptions.ApiException as create_err:
                        if create_err.status != 409:
                            raise
                        # Lost a race with a delete that started after our read:
                        # the object is mid-deletion. Wait it out and retry once.
                        log_to_client(
                            "Previous deployment still terminating; waiting to retry creation...",
                            step="DEPLOY",
                        )
                        if not wait_for_deployment_absent(
                            k8s_apps, deploy_name, target_namespace, 180
                        ):
                            raise Exception(
                                f"Timed out waiting for the previous '{deploy_name}' deployment to be deleted"
                            )
                        k8s_apps.create_namespaced_deployment(
                            namespace=target_namespace, body=deployment_obj
                        )
                    log_to_client("Creation successful.", step="COMPLETE")
                else:
                    raise Exception("Deployment failed. Check build logs.")

            # --- STEP 9: ENSURE SERVICE EXISTS ---
            try:
                k8s_core.read_namespaced_service(name=deploy_name, namespace=target_namespace)
                # Optional: patch to correct targetPort if needed
                k8s_core.patch_namespaced_service(
                    name=deploy_name, namespace=target_namespace,
                    body={"spec": {"ports": [{"name":"http","port":80,"targetPort":app_port}],
                                   "selector": {"app": deploy_name}}}
                )

            except client.exceptions.ApiException as e:
                if e.status == 404:
                    # Create a simple ClusterIP service (Internal Only)
                    svc = client.V1Service(
                        metadata=client.V1ObjectMeta(name=deploy_name, namespace=target_namespace),
                        spec=client.V1ServiceSpec(
                            selector={"app": deploy_name},
                            ports=[client.V1ServicePort(port=80, target_port=app_port)],
                            type="ClusterIP"
                        )
                    )
                    k8s_core.create_namespaced_service(namespace=target_namespace, body=svc)

            ok = wait_for_deployment_ready(k8s_apps, deploy_name, target_namespace, 180)
            if not ok:
                raise Exception("Deployment did not become Ready within timeout")

            # --- STEP 8: CONSTRUCT DNS LINK ---
            # Format: http://{service_name}.{namespace}.svc.cluster.local
            internal_dns_url = f"http://{deploy_name}.{target_namespace}.svc.cluster.local"

            log_to_client(f"App deployed internally at: {internal_dns_url}", step="COMPLETE")

            # --- STEP 8b: STREAM THE DEPLOYED CONTAINER'S RUNTIME LOGS ---
            # The pipeline script runs at container start and can take a while
            # (dependency install, data load, compute). A single early snapshot
            # would be empty, so poll the pod logs for a bounded window and stream
            # only newly-appended lines — this surfaces the script's own output.
            try:
                pod_name = None
                for _ in range(15):  # wait up to ~30s for a running pod
                    pods = k8s_core.list_namespaced_pod(
                        namespace=target_namespace, label_selector=f"app={deploy_name}"
                    )
                    running = [p for p in pods.items if (p.status and p.status.phase == "Running")]
                    if running:
                        pod_name = running[0].metadata.name
                        break
                    socketio.sleep(2)
                if pod_name:
                    log_to_client("--- Application logs ---", step="APP_LOG")
                    sent = 0
                    idle_polls = 0
                    for _ in range(40):  # up to ~120s of runtime logs
                        try:
                            raw = k8s_core.read_namespaced_pod_log(
                                name=pod_name, namespace=target_namespace, tail_lines=2000
                            )
                        except Exception:
                            raw = ""
                        if isinstance(raw, bytes):
                            raw = raw.decode("utf-8", "replace")
                        raw = raw or ""
                        # The k8s client returns the string "b''" (repr of empty
                        # bytes) when the pod has produced no logs yet — treat as empty
                        # so we keep polling until the script actually prints.
                        if raw.strip() in ("b''", 'b""'):
                            raw = ""
                        lines = raw.splitlines()
                        if len(lines) > sent:
                            for line in lines[sent:]:
                                socketio.emit("build_log", {"log": line})
                            sent = len(lines)
                            idle_polls = 0
                            # Stop once the wrapper signals the script finished.
                            if any("Pipeline script completed." in ln for ln in lines):
                                break
                        else:
                            idle_polls += 1
                            # No new output for a few polls -> script finished or errored & idling.
                            if sent > 0 and idle_polls >= 3:
                                break
                        socketio.sleep(3)
                    if sent == 0:
                        socketio.emit("build_log", {"log": "(no application output captured yet)"})
                    log_to_client("--- End of application logs ---", step="APP_LOG")
            except Exception as _log_err:
                log_to_client(f"(Could not fetch application logs: {_log_err})", step="APP_LOG")

            emit('pipeline_status', {
                'status': 'SUCCESS',
                'url': internal_dns_url,
                'message': 'App accessible via UI Proxy'
            })

    except Exception as e:
        log_to_client(f"Pipeline failed: {e}", step="ERROR")
        socketio.emit("pipeline_status", {"status": "ERROR", "message": str(e)})


def parse_env_file(env_file_path):
    """Reads a .env file and returns a dict of key-value pairs."""
    data = {}
    if not os.path.exists(env_file_path):
        return data
    with open(env_file_path, "r", encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.lower().startswith("export "):
                line = line[7:].lstrip()
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            if (value.startswith('"') and value.endswith('"')) or (value.startswith("'") and value.endswith("'")):
                value = value[1:-1]
            if not key:
                continue
            data[key] = value
    return data


def create_docker_run_config(name, image, env_dict=None):
    """Creates a dict of kwargs for docker.containers.run()."""
    return {
        "image": image,
        "name": name,
        "detach": True,
        "network": DOCKER_NETWORK,
        "ports": {"5000/tcp": None},
        "environment": env_dict or {},
        "labels": {"managed-by": "adk-builder", "app": name},
        "restart_policy": {"Name": "unless-stopped"}
    }


def wait_for_container_ready(docker_client, container_name, timeout_seconds=120):
    """Polls Docker container status until it's running or timeout."""
    import time
    start = time.time()
    while time.time() - start < timeout_seconds:
        try:
            container = docker_client.containers.get(container_name)
            if container.status == "running":
                return True
        except docker_lib.errors.NotFound:
            pass
        time.sleep(2)
    return False


def fix_dockerfile_cmd(build_context_path):
    """If the Dockerfile CMD references a Python file that doesn't exist, replace it with the actual entry point."""
    import re as _re
    dockerfile = os.path.join(build_context_path, "Dockerfile")
    if not os.path.exists(dockerfile):
        return
    with open(dockerfile) as f:
        content = f.read()
    # Find CMD ["python", "somefile.py"] or CMD python somefile.py
    m = _re.search(r'CMD\s+(?:\["python[^"]*",\s*"([^"]+\.py)"\]|python\S*\s+(\S+\.py))', content)
    if not m:
        return
    referenced = m.group(1) or m.group(2)
    if os.path.exists(os.path.join(build_context_path, referenced)):
        return  # file exists, nothing to fix
    # Find the actual entry point
    for candidate in ("app.py", "main.py", "run.py", "server.py"):
        if os.path.exists(os.path.join(build_context_path, candidate)):
            new_content = content.replace(referenced, candidate)
            with open(dockerfile, "w") as f:
                f.write(new_content)
            return


def detect_app_port(build_context_path, default=8000):
    """Detect the port the app listens on from EXPOSE in Dockerfile or Python source."""
    import re as _re
    dockerfile = os.path.join(build_context_path, "Dockerfile")
    if os.path.exists(dockerfile):
        with open(dockerfile) as f:
            for line in f:
                m = _re.match(r'^\s*EXPOSE\s+(\d+)', line.strip(), _re.IGNORECASE)
                if m:
                    return int(m.group(1))
    # Scan Python files for common port patterns
    for fname in ("app.py", "main.py", "run.py", "server.py"):
        fpath = os.path.join(build_context_path, fname)
        if not os.path.exists(fpath):
            continue
        with open(fpath) as f:
            content = f.read()
        for pattern in [
            r'PORT\s*=\s*(\d+)',
            r'port\s*=\s*(\d+)',
            r'app\.run\([^)]*port\s*=\s*(\d+)',
            r'HTTPServer\(\s*\(\s*[^,]+,\s*(\d+)',
            r'server_address\s*=\s*\(\s*[^,]+,\s*(\d+)',
        ]:
            m = _re.search(pattern, content)
            if m:
                return int(m.group(1))
    return default


def create_deployment_object(name, image, namespace, secret_name=None, app_port=8000, cname=None,
                             source_annotations=None):
    """Creates a V1Deployment object for the runner"""

    env_from = []
    if secret_name:
        env_from = [
                client.V1EnvFromSource(secret_ref=client.V1SecretEnvSource(name=secret_name))
                ]


    container = client.V1Container(
        name="app-container",
        image=image,
        image_pull_policy="Always",
        ports=[client.V1ContainerPort(container_port=app_port)],
        env_from=env_from,
        readiness_probe=client.V1Probe(
            tcp_socket=client.V1TCPSocketAction(port=app_port),
            period_seconds=10,
            timeout_seconds=5,
            failure_threshold=6
        ),
    )

    template = client.V1PodTemplateSpec(
        metadata=client.V1ObjectMeta(
            labels={"app": name},
            annotations={"pipeline-cname": cname or name},
        ),
        spec=client.V1PodSpec(
            containers=[container],
            image_pull_secrets=[client.V1LocalObjectReference(name="regcred")],  # << add
        ),
    )


    spec = client.V1DeploymentSpec(
        replicas=1,
        selector=client.V1LabelSelector(match_labels={"app": name}),
        template=template,
    )

    deployment = client.V1Deployment(
        api_version="apps/v1",
        kind="Deployment",
        metadata=client.V1ObjectMeta(name=name, namespace=namespace, annotations=source_annotations),
        spec=spec,
    )
    return deployment



def find_existing_secret(k8s_core, namespace, candidates):
    """Return the first existing Secret name from the ordered candidates list."""
    for name in [c for c in candidates if c]:
        try:
            k8s_core.read_namespaced_secret(name=name, namespace=namespace)
            return name
        except client.exceptions.ApiException as e:
            if e.status == 404:
                continue
            else:
                raise
    return None


def create_env_secret(secret_name, namespace, env_file_path=None, extra_vars: dict | None = None):
    """Reads a .env file and/or a dict of extra vars and creates a Kubernetes Secret"""
    data = {}

    if env_file_path and not os.path.exists(env_file_path):
        pass  # no file; extra_vars will be checked below
    elif env_file_path:
        with open(env_file_path, "r", encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()

                # Skip empty or commented lines
                if not line or line.startswith("#"):
                    continue

                # Optional 'export ' prefix
                if line.lower().startswith("export "):
                    line = line[7:].lstrip()

                # Must contain '='
                if "=" not in line:
                    # Safely ignore malformed lines instead of crashing
                    continue

                key, value = line.split("=", 1)

                key = key.strip()
                value = value.strip()

                # Trim surrounding quotes if present
                if (value.startswith('"') and value.endswith('"')) or (value.startswith("'") and value.endswith("'")):
                    value = value[1:-1]

                # Skip if key is empty
                if not key:
                    continue

                data[key] = value

    if extra_vars:
        data.update({k: str(v) for k, v in extra_vars.items() if k})

    if not data:
        return None

    # Use string_data so client handles base64 encoding for us
    secret = client.V1Secret(
        metadata=client.V1ObjectMeta(name=secret_name, namespace=namespace),
        string_data=data,
        type="Opaque",
    )
    return secret



def wait_for_deployment_absent(api, name, namespace, timeout_seconds=120):
    """Block until a deployment is fully gone from the API server.

    Kubernetes deletion is asynchronous: the object lingers in a Terminating
    state until its finalizers/pods are cleaned up. Creating a replacement
    during that window fails with 409 AlreadyExists ("object is being
    deleted"), so callers must wait for the object to actually disappear.
    """
    import time
    start = time.time()
    while time.time() - start < timeout_seconds:
        try:
            api.read_namespaced_deployment(name=name, namespace=namespace)
        except client.exceptions.ApiException as e:
            if e.status == 404:
                return True
            raise
        time.sleep(2)
    return False


def wait_for_deployment_ready(api, name, namespace, timeout_seconds=120):
    import time
    start = time.time()
    while time.time() - start < timeout_seconds:
        try:
            dep = api.read_namespaced_deployment(name=name, namespace=namespace)
        except client.exceptions.ApiException as e:
            if e.status == 404:
                return False
            raise
        desired = dep.status.replicas or 0
        ready   = dep.status.ready_replicas or 0
        if desired > 0 and ready == desired:
            return True
        time.sleep(2)
    return False


def acr_tag_exists(registry, repo, tag, dockerconfigjson_path="/root/.docker/config.json"):
    with open(dockerconfigjson_path, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    cred = cfg["auths"][registry]
    username = cred.get("username", "")
    password = cred.get("password", "")
    # 1) Get bearer token
    r = requests.get(
        f"https://{registry}/oauth2/token",
        params={"service": registry, "scope": f"repository:{repo}:pull"},
        auth=(username, password),
        timeout=10,
    )
    r.raise_for_status()
    token = r.json()["access_token"]
    # 2) Query manifest
    h = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.docker.distribution.manifest.v2+json",
    }
    r = requests.get(f"https://{registry}/v2/{repo}/manifests/{tag}", headers=h, timeout=10)
    return r.status_code == 200



if __name__ == "__main__":
    print("Starting WebSocket Server on 0.0.0.0:5000...")
    socketio.run(app, host="0.0.0.0", port=5000)