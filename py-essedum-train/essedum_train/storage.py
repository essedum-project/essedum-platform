"""Object-storage access through fsspec (s3fs for MinIO/S3, memory:// for tests)."""
import os
from typing import Any, Dict, List, Optional

import fsspec


class Store:
    """A directory-like view of a URI. `child()` narrows it to a sub-prefix."""

    def __init__(self, fs, path: str, uri: str):
        self.fs = fs
        self.path = path.rstrip("/")
        self.uri = uri.rstrip("/")

    @classmethod
    def open(cls, uri: str, storage_options: Optional[Dict[str, Any]] = None) -> "Store":
        fs, path = fsspec.core.url_to_fs(uri, **(storage_options or {}))
        return cls(fs, path, uri)

    def child(self, rel: str) -> "Store":
        rel = rel.strip("/")
        return Store(self.fs, f"{self.path}/{rel}", f"{self.uri}/{rel}")

    def _p(self, rel: str) -> str:
        rel = rel.strip("/")
        return f"{self.path}/{rel}" if rel else self.path

    def exists(self, rel: str = "") -> bool:
        return self.fs.exists(self._p(rel))

    def size(self, rel: str) -> int:
        return self.fs.size(self._p(rel))

    def put_file(self, local: str, rel: str) -> None:
        self.fs.put_file(local, self._p(rel))

    def put_bytes(self, data: bytes, rel: str) -> None:
        self.fs.pipe_file(self._p(rel), data)

    def get_bytes(self, rel: str) -> bytes:
        """Raises FileNotFoundError when the object is missing."""
        return self.fs.cat_file(self._p(rel))

    def get_file(self, rel: str, local: str) -> None:
        os.makedirs(os.path.dirname(local) or ".", exist_ok=True)
        self.fs.get_file(self._p(rel), local)

    def ls_names(self, rel: str = "") -> List[str]:
        try:
            entries = self.fs.ls(self._p(rel), detail=False)
        except FileNotFoundError:
            return []
        return [e.rstrip("/").rsplit("/", 1)[-1] for e in entries]

    def download_tree(self, rel: str, local_dir: str) -> List[str]:
        """Copy every object under `rel` into local_dir. Returns relative paths."""
        prefix = self._p(rel)
        names = []
        for remote in self.fs.find(prefix):
            name = remote[len(prefix):].lstrip("/")
            names.append(name)
            self.fs.get_file(remote, os.path.join(local_dir, name))
        return names
