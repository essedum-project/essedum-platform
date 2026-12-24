"""Init container (fetch-inputs) for MTaaS training runs.

Copies the objects under ESSEDUM_INPUT_URI into $ESSEDUM_WORKDIR/inputs (default /workspace/inputs), so the trainer
starts with its dataset already on local disk. It reads the same ESSEDUM_* and AWS_* variables the executor puts on
the pod. The trainer's SDK (essedum-train) reads checkpoints itself, so only inputs are fetched here.

Exit codes follow the training contract:
    0   done (or no ESSEDUM_INPUT_URI, nothing to fetch)
    1   retryable: storage or local I/O error
    42  permanent: bad input URI, outside the run's bucket or project, or no objects under it
"""
import os
import sys
from urllib.parse import urlparse

EXIT_OK, EXIT_RETRYABLE, EXIT_PERMANENT = 0, 1, 42


def log(message):
    print(f"[fetch-inputs] {message}", file=sys.stderr, flush=True)


def parse_input_uri(uri, bucket, project):
    """Returns (bucket, prefix) for an s3:// URI that is inside the run's bucket and project. Raises ValueError otherwise."""
    parsed = urlparse(uri)
    if parsed.scheme != "s3" or not parsed.netloc:
        raise ValueError("ESSEDUM_INPUT_URI must be an s3:// URI")
    if parsed.netloc != bucket:
        raise ValueError(f"ESSEDUM_INPUT_URI must be in bucket {bucket}")
    key = parsed.path.lstrip("/")
    if not key.startswith(f"{project}/"):
        raise ValueError(f"ESSEDUM_INPUT_URI must be under the project prefix {project}/")
    return bucket, key if key.endswith("/") else key + "/"


def make_client(env):
    import boto3  # imported here so the module and its tests run without boto3 installed

    return boto3.client("s3", endpoint_url=env.get("AWS_ENDPOINT_URL") or None,
                        region_name=env.get("AWS_DEFAULT_REGION") or "us-east-1")


def copy_prefix(s3, bucket, prefix, dest):
    """Downloads every object under prefix into dest, keeping the paths relative to prefix. Returns the object count."""
    count = 0
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            relative = obj["Key"][len(prefix):]
            if not relative or relative.endswith("/"):
                continue
            target = os.path.normpath(os.path.join(dest, relative))
            if not target.startswith(os.path.normpath(dest) + os.sep):
                raise ValueError(f"object key escapes the inputs directory: {obj['Key']}")
            os.makedirs(os.path.dirname(target), exist_ok=True)
            s3.download_file(bucket, obj["Key"], target)
            count += 1
    return count


def main(env=os.environ, client=None):
    code = env.get("ESSEDUM_CODE_URI", "").strip()
    if code:
        try:
            bucket, prefix = parse_input_uri(code, env.get("ESSEDUM_STORAGE_BUCKET", ""), env.get("ESSEDUM_PROJECT", ""))
            dest = os.path.join(env.get("ESSEDUM_WORKDIR", "/workspace").strip() or "/workspace", "code")
            client = client or make_client(env)
            count = copy_prefix(client, bucket, prefix, dest)
            if not count:
                raise ValueError("pipeline snapshot contains no code")
            log(f"staged {count} saved pipeline file(s)")
        except ValueError as e:
            log(f"permanent error: {e}")
            return EXIT_PERMANENT
        except Exception as e:
            log(f"retryable error staging pipeline: {e}")
            return EXIT_RETRYABLE
    uri = env.get("ESSEDUM_INPUT_URI", "").strip()
    if not uri:
        log("no ESSEDUM_INPUT_URI, nothing to fetch")
        return EXIT_OK
    try:
        bucket, prefix = parse_input_uri(uri, env.get("ESSEDUM_STORAGE_BUCKET", ""), env.get("ESSEDUM_PROJECT", ""))
    except ValueError as e:
        log(f"permanent error: {e}")
        return EXIT_PERMANENT

    dest = os.path.join(env.get("ESSEDUM_WORKDIR", "/workspace").strip() or "/workspace", "inputs")
    try:
        s3 = client or make_client(env)
        count = copy_prefix(s3, bucket, prefix, dest)
    except ValueError as e:
        log(f"permanent error: {e}")
        return EXIT_PERMANENT
    except Exception as e:  # botocore and OSError failures are retryable; the executor re-runs the attempt
        log(f"retryable error: {e}")
        return EXIT_RETRYABLE
    if count == 0:
        log(f"permanent error: no objects under s3://{bucket}/{prefix}")
        return EXIT_PERMANENT
    log(f"copied {count} object(s) from s3://{bucket}/{prefix} to {dest}")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
