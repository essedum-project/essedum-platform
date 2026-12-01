#!/usr/bin/env bash
# Usage: scripts/release.sh <version> [<tag-message>]
#
# Bumps src/python/pyproject.toml and src/python/uv.lock, commits,
# creates an annotated tag, and prints the push commands.
# Does not push automatically.
#
# __init__.py files are not touched — they derive __version__ from
# importlib.metadata at runtime (pyproject.toml is the single source).
#
# Example:
#   scripts/release.sh 0.5.0 "v0.5.0 — short description"

set -euo pipefail

VERSION="${1:?Usage: $0 <version> [<tag-message>]}"
VERSION="${VERSION#v}"   # strip leading 'v' if supplied

TAG="v${VERSION}"
TAG_MSG="${2:-${TAG}}"

PYPROJECT="src/python/pyproject.toml"
LOCKFILE="src/python/uv.lock"

# Validate semver-ish format
if ! [[ "${VERSION}" =~ ^[0-9]+\.[0-9]+\.[0-9]+([-+].+)?$ ]]; then
    echo "ERROR: '${VERSION}' does not look like a semantic version (e.g. 0.5.0)" >&2
    exit 1
fi

# Must be on a clean tree
if ! git diff --quiet || ! git diff --cached --quiet; then
    echo "ERROR: working tree is dirty — commit or stash changes first" >&2
    exit 1
fi

# Must be on main
CURRENT_BRANCH="$(git rev-parse --abbrev-ref HEAD)"
if [ "${CURRENT_BRANCH}" != "main" ]; then
    echo "ERROR: releases must be cut from main (currently on '${CURRENT_BRANCH}')" >&2
    exit 1
fi

# Check tag does not already exist
if git rev-parse "${TAG}" >/dev/null 2>&1; then
    echo "ERROR: tag ${TAG} already exists — delete it first if you want to re-release" >&2
    exit 1
fi

CURRENT_VERSION=$(python3 -c "
import tomllib
with open('${PYPROJECT}', 'rb') as f:
    data = tomllib.load(f)
print(data['project']['version'])
")
echo "Current version: ${CURRENT_VERSION}"
echo "New version:     ${VERSION}"

# Bump pyproject.toml
python3 - <<PYEOF
import re, pathlib
p = pathlib.Path("${PYPROJECT}")
text = p.read_text()
text = re.sub(r'^version = ".*"', 'version = "${VERSION}"', text, count=1, flags=re.MULTILINE)
p.write_text(text)
PYEOF
echo "Bumped ${PYPROJECT}"

# Bump a2a-telecom version in uv.lock
python3 - <<PYEOF
import re, pathlib
p = pathlib.Path("${LOCKFILE}")
text = p.read_text()
updated = re.sub(
    r'(name = "a2a-telecom"\nversion = )"[^"]+"',
    r'\g<1>"${VERSION}"',
    text,
)
p.write_text(updated)
PYEOF
echo "Bumped ${LOCKFILE}"

git add "${PYPROJECT}" "${LOCKFILE}"
git commit -m "chore: bump Python package to v${VERSION}"
git tag -a "${TAG}" -m "${TAG_MSG}"

echo ""
echo "Done. Push with:"
echo "  git push && git push origin ${TAG}"
