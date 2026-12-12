#!/usr/bin/env bash
# Regenerate from a sibling MCP checkout inside its local test sandbox.
set -euo pipefail
plugin=$(cd "$(dirname "$0")/.." && pwd -P)
mcp=$(cd "${1:-$plugin/../mindgraph-mcp}" && pwd -P)
cd "$mcp"
[[ -d node_modules && -f scripts/test-isolated.sh ]] || {
    echo "Expected a mindgraph-mcp checkout with npm ci and npm run build completed." >&2
    exit 1
}
# The sandbox mounts only the MCP checkout. Keep both generated files there
# until both generators succeed, then copy them back to the plugin.
stage=$(mktemp -d node_modules/.hermes-sync.XXXXXXXX)
trap 'rm -rf -- "$stage"' EXIT
mkdir -p "$stage/scripts" "$stage/tests/fixtures"
cp "$plugin"/scripts/{sync_from_mcp,gen_mcp_fixtures}.mjs "$stage/scripts/"
bash scripts/test-isolated.sh --exec sh -eu -c '
    node "$1/scripts/sync_from_mcp.mjs" "$PWD"
    node "$1/scripts/gen_mcp_fixtures.mjs" "$PWD"
' sh "$stage"
cp "$stage/mcp_contract.json" "$plugin/"
cp "$stage/tests/fixtures/mcp_requests.json" "$plugin/tests/fixtures/"
