"""Object storage for checkpoints. Two backends with one interface:

- LocalStorage: a directory tree. s3://bucket/key maps to <root>/bucket/key. Used by tests and local runs.
- S3Storage: S3 or MinIO through boto3 (imported lazily). Endpoint and credentials come from the standard
  AWS_ENDPOINT_URL / AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY environment variables that the executor sets.
"""
import os


def split_s3(uri):
    if not uri.startswith("s3://"):
        raise ValueError(f"not an s3:// URI: {uri}")
    rest = uri[len("s3://"):]
    bucket, _, key = rest.partition("/")
    if not bucket:
        raise ValueError(f"missing bucket in {uri}")
    return bucket, key


class LocalStorage:
    def __init__(self, root):
        self.root = root

    def _path(self, uri):
        bucket, key = split_s3(uri)
        return os.path.join(self.root, bucket, *[p for p in key.split("/") if p])

    def put_bytes(self, uri, data):
        path = self._path(uri)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)

    def get_bytes(self, uri):
        with open(self._path(uri), "rb") as f:
            return f.read()

    def exists(self, uri):
        return os.path.exists(self._path(uri))

    def list_children(self, prefix_uri):
        """Names of the immediate children (files and folders) under a prefix. Empty when the prefix is missing."""
        path = self._path(prefix_uri)
        if not os.path.isdir(path):
            return []
        return sorted(os.listdir(path))


class S3Storage:
    def __init__(self, client=None):
        if client is None:
            import boto3  # lazy: the local backend does not need it
            client = boto3.client("s3", endpoint_url=os.environ.get("AWS_ENDPOINT_URL") or None,
                                  region_name=os.environ.get("AWS_DEFAULT_REGION", "us-east-1"))
        self.client = client

    def put_bytes(self, uri, data):
        bucket, key = split_s3(uri)
        self.client.put_object(Bucket=bucket, Key=key, Body=data)

    def get_bytes(self, uri):
        bucket, key = split_s3(uri)
        return self.client.get_object(Bucket=bucket, Key=key)["Body"].read()

    def exists(self, uri):
        bucket, key = split_s3(uri)
        try:
            self.client.head_object(Bucket=bucket, Key=key)
            return True
        except Exception:
            return False

    def list_children(self, prefix_uri):
        bucket, prefix = split_s3(prefix_uri)
        if prefix and not prefix.endswith("/"):
            prefix += "/"
        resp = self.client.list_objects_v2(Bucket=bucket, Prefix=prefix, Delimiter="/")
        names = []
        for cp in resp.get("CommonPrefixes", []):
            names.append(cp["Prefix"][len(prefix):].rstrip("/"))
        for obj in resp.get("Contents", []):
            name = obj["Key"][len(prefix):]
            if name:
                names.append(name)
        return sorted(set(names))


def copy_file(storage, local_path, uri):
    with open(local_path, "rb") as f:
        storage.put_bytes(uri, f.read())


__all__ = ["LocalStorage", "S3Storage", "split_s3", "copy_file"]
