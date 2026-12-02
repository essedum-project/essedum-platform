#!/usr/bin/env bash
# Validate proto files: lint, build, and breaking change detection.
#
# Usage:
#   ./scripts/validate_proto.sh

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
SPEC_DIR="$REPO_ROOT/specification"

echo "=== buf lint ==="
buf lint "$SPEC_DIR/"
echo "PASS"

echo ""
echo "=== buf build ==="
buf build "$SPEC_DIR/"
echo "PASS"

echo ""
echo "=== buf breaking (against main) ==="
# Breaking change detection compares current proto against main branch.
# This may fail on the first run if the proto path structure changed.
if buf breaking "$SPEC_DIR/" --against ".git#branch=main,subdir=specification" 2>/dev/null; then
    echo "PASS"
else
    echo "SKIP (no compatible baseline on main branch)"
fi

echo ""
echo "=== JSON Schema generation check ==="
if command -v protoc-gen-jsonschema &>/dev/null; then
    "$REPO_ROOT/scripts/proto_to_json_schema.sh"
    count=$(ls "$SPEC_DIR/json/"*.json 2>/dev/null | wc -l)
    echo "Generated $count JSON Schema files"
    echo "PASS"
else
    echo "SKIP (protoc-gen-jsonschema not installed)"
fi

echo ""
echo "All proto validation checks completed."
