#!/usr/bin/env bash
# Check that the TMF MCP server and Triaging Agent are up.
# Usage: ./verify.sh [agent_base_url] [mcp_base_url]
#   compose:    ./verify.sh http://localhost:8086 http://localhost:8800
#   k8s (port-forward first):
#     kubectl -n vibe-agents port-forward svc/tmf-triaging-agent 8086:8086 &
#     kubectl -n vibe-mcp    port-forward svc/tmf-mcp-server     8800:8800 &
AGENT="${1:-http://localhost:8086}"; MCP="${2:-http://localhost:8800}"
fail=0
check() { # name, ok(0/1), detail
  if [ "$2" = 0 ]; then printf "  PASS  %s %s\n" "$1" "$3"; else printf "  FAIL  %s %s\n" "$1" "$3"; fail=1; fi; }

echo "== MCP server ($MCP)"
code=$(curl -s -o /dev/null -m 8 -w '%{http_code}' -X POST "$MCP/mcp" \
  -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"verify","version":"1"}}}')
[ "$code" = 200 ]; check "initialize" $? "(HTTP $code)"

echo "== Triaging agent ($AGENT)"
code=$(curl -s -o /dev/null -m 8 -w '%{http_code}' "$AGENT/healthz")
[ "$code" = 200 ]; check "/healthz (process alive)" $? "(HTTP $code)"
ready=$(curl -s -m 12 -w '\n%{http_code}' "$AGENT/readyz"); rcode=${ready##*$'\n'}; rbody=${ready%$'\n'*}
[ "$rcode" = 200 ]; check "/readyz (agent -> MCP, tools listed)" $? "(HTTP $rcode) $rbody"
name=$(curl -s -m 8 "$AGENT/.well-known/agent.json" | python3 -c 'import sys,json;print(json.load(sys.stdin).get("name",""))' 2>/dev/null)
[ -n "$name" ]; check "agent card" $? "($name)"

echo "== Registration (informational; depends on Adapter/Fabric)"
curl -s -m 20 "$AGENT/status"; echo
echo "   in_sync=true means registered with the Fabric (and proxy, if configured)."
echo "   Not registered? run: curl -X POST $AGENT/register   (agent also retries every 60s)"
exit $fail
