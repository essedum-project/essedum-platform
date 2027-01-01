"""Artifact: a directory of files that one step produces and a later step consumes (design: workflow).

The file list (relative path, size, SHA-256) is the artifact's manifest. Its digest stands in for the files in cache
keys, so a cache key never reads file bytes. The local directory is never serialised: a consumer downloads the files
from the URI when it needs them.
"""
import hashlib
import json
import os
from typing import List, Optional

from pydantic import BaseModel, Field

from essedum_train.errors import PermanentError

_step_dir = None  # set by the workflow runner while a step runs; relative Artifact paths resolve against it


def set_step_dir(path):
    global _step_dir
    _step_dir = path


def current_step_dir():
    return _step_dir


class ArtifactFile(BaseModel):
    path: str      # relative to the artifact root, always "/" separated
    size: int
    sha256: str


class Artifact(BaseModel):
    path: Optional[str] = Field(default=None, exclude=True)  # local directory, never serialised
    uri: str = ""                                             # storage prefix once uploaded, ends with "/"
    files: List[ArtifactFile] = []

    @classmethod
    def from_dir(cls, path: str) -> "Artifact":
        """Scans a local directory. A relative path resolves against the running step's directory."""
        if not os.path.isabs(path):
            if _step_dir is None:
                raise PermanentError(f"relative artifact path {path!r} is only valid inside a running step")
            path = os.path.join(_step_dir, path)
        if not os.path.isdir(path):
            raise PermanentError(f"artifact directory not found: {path}")
        files = []
        for root, dirs, names in os.walk(path):
            dirs.sort()
            for name in sorted(names):
                full = os.path.join(root, name)
                with open(full, "rb") as f:
                    data = f.read()
                files.append(ArtifactFile(path=os.path.relpath(full, path).replace(os.sep, "/"),
                                          size=len(data), sha256=hashlib.sha256(data).hexdigest()))
        files.sort(key=lambda f: f.path)
        return cls(path=path, files=files)

    @property
    def digest(self) -> str:
        manifest = json.dumps([f.model_dump() for f in self.files], sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(manifest.encode("utf-8")).hexdigest()


def map_artifacts(value, fn, path=()):
    """Returns value with every Artifact replaced by fn(artifact, "field/path"). The path is "" at the top level."""
    if isinstance(value, Artifact):
        return fn(value, "/".join(path))
    if isinstance(value, BaseModel):
        return value.model_copy(update={name: map_artifacts(getattr(value, name), fn, path + (name,))
                                        for name in type(value).model_fields})
    if isinstance(value, dict):
        return {k: map_artifacts(v, fn, path + (str(k),)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [map_artifacts(v, fn, path + (str(i),)) for i, v in enumerate(value)]
    return value
