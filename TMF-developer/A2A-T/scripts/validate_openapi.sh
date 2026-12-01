#!/usr/bin/env bash
# Validate the OpenAPI 3.1 specification.
#
# Usage:
#   ./scripts/validate_openapi.sh

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SPEC_FILE="$SCRIPT_DIR/../specification/openapi/a2a_telecom_rest.yaml"

echo "=== Validating OpenAPI spec ==="
echo "File: $SPEC_FILE"

# Check file exists
if [ ! -f "$SPEC_FILE" ]; then
    echo "ERROR: OpenAPI spec file not found"
    exit 1
fi

# Basic YAML validation
python3 -c "
import yaml, sys
with open('$SPEC_FILE') as f:
    spec = yaml.safe_load(f)
assert spec.get('openapi', '').startswith('3.1'), 'Not OpenAPI 3.1'
paths = spec.get('paths', {})
print(f'OpenAPI version: {spec[\"openapi\"]}')
print(f'Title: {spec[\"info\"][\"title\"]}')
print(f'Paths: {len(paths)}')
print(f'Tags: {len(spec.get(\"tags\", []))}')
print(f'Schemas: {len(spec.get(\"components\", {}).get(\"schemas\", {}))}')
print(f'Security schemes: {len(spec.get(\"components\", {}).get(\"securitySchemes\", {}))}')
# Count operations
ops = 0
for path, methods in paths.items():
    for method in methods:
        if method in ('get', 'post', 'put', 'delete', 'patch'):
            ops += 1
print(f'Total operations: {ops}')
print('PASS')
"
