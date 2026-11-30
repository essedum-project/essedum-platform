"""Artifacts: a directory produced by a step, referenced by URI and manifest hash."""
import hashlib
import json
import os
import shutil
from typing import Optional

from pydantic import BaseModel

from . import manifest as mf
from .errors import EssedumError, PermanentError
from .events import utc_now
from .storage import Store


class Artifact(BaseModel):
    uri: Optional[str] = None      # remote location, set once published
    sha256: Optional[str] = None   # SHA-256 of the directory's MANIFEST.json
    local: Optional[str] = None    # local directory, when this process produced it

    @classmethod
    def from_dir(cls, name: str) -> "Artifact":
        """A local directory inside the current step's workspace, to be filled by the step."""
        from .runtime import current
        return cls(local=current().step_local_dir(name))

    def localize(self) -> str:
        """Return a local directory with the artifact's files, downloading and verifying if needed."""
        from .runtime import current
        if self.local and os.path.isdir(self.local):
            return self.local
        if not self.uri:
            raise PermanentError("artifact has neither a local directory nor a uri")
        rt = current()
        digest = hashlib.sha256(self.uri.encode()).hexdigest()[:16]
        dest = os.path.join(rt.ctx.workspace, "artifacts", digest)
        if not os.path.isdir(dest):
            tmp = dest + ".partial"
            shutil.rmtree(tmp, ignore_errors=True)
            rt.open(self.uri).download_tree("", tmp)
            verify_dir(tmp, self.sha256)
            os.replace(tmp, dest)
        self.local = dest
        return dest


def publish(artifact: Artifact, dest: Store) -> None:
    """Upload a local artifact directory, MANIFEST.json last, and fill in uri and sha256."""
    if not artifact.local or not os.path.isdir(artifact.local):
        raise PermanentError(f"artifact directory not found: {artifact.local}")
    m = mf.build(artifact.local, {"kind": "artifact", "createdAt": utc_now()})
    for f in m["files"]:
        dest.put_file(os.path.join(artifact.local, f["path"]), f["path"])
    raw = mf.serialize(m)
    dest.put_bytes(raw, mf.MANIFEST)
    artifact.uri = dest.uri
    artifact.sha256 = mf.sha256_bytes(raw)


def verify_dir(local_dir: str, expected_sha: Optional[str]) -> None:
    raw_path = os.path.join(local_dir, mf.MANIFEST)
    with open(raw_path, "rb") as f:
        raw = f.read()
    if expected_sha and mf.sha256_bytes(raw) != expected_sha:
        raise EssedumError("artifact manifest does not match the recorded hash")
    for entry in json.loads(raw)["files"]:
        path = os.path.join(local_dir, entry["path"])
        if not os.path.exists(path) or mf.sha256_file(path) != entry["sha256"]:
            raise EssedumError(f"artifact file failed checksum: {entry['path']}")
