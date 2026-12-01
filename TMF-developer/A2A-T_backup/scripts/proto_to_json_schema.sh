#!/usr/bin/env bash
# Generate JSON Schema from proto files using protoc-gen-jsonschema.
#
# Prerequisites:
#   - buf CLI (https://buf.build/docs/installation)
#   - protoc-gen-jsonschema (go install github.com/chrusty/protoc-gen-jsonschema/cmd/protoc-gen-jsonschema@latest)
#
# Usage:
#   ./scripts/proto_to_json_schema.sh

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
OUT_DIR="$REPO_ROOT/specification/json"

# Ensure output directory exists
mkdir -p "$OUT_DIR"

# Clean previous output
rm -f "$OUT_DIR"/*.json

# Generate JSON Schema with camelCase field names
buf generate "$REPO_ROOT/specification/" \
  --template '{"version":"v2","plugins":[{"local":["protoc-gen-jsonschema"],"out":"'"$OUT_DIR"'","opt":["json_fieldnames"]}]}'

echo "JSON Schema files generated in $OUT_DIR:"
ls "$OUT_DIR"
