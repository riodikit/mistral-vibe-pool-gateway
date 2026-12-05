#!/bin/sh
# One-command setup for the Mistral Vibe pool gateway.
#
#   ./setup.sh                     # install + wire every client + status
#   ./setup.sh --no-clients        # install only
#   ./setup.sh --key <VIBE_KEY>    # no keyring / ~/.vibe/.env needed
#   ./setup.sh uninstall           # stop and remove the service
#   ./setup.sh uninstall --purge   # also remove the key and local databases
#   ./setup.sh status              # health, plan, budget
#
# The key is never echoed. Without a key in the keyring or ~/.vibe/.env, run
# ./set-key.sh first (it writes gateway.env without touching shell history).
set -eu
DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
POOLCTL="$DIR/poolctl.py"

usage() {
  cat >&2 <<'EOF'
usage: ./setup.sh [install [--key KEY] [--no-clients] | uninstall [--purge] | status]
  (no command)  install, wire every client, print status
EOF
}

case "${1:-install}" in
  install)   shift || true; exec python3 "$POOLCTL" setup "$@" ;;
  uninstall) shift; exec python3 "$POOLCTL" uninstall "$@" ;;
  status)    exec python3 "$POOLCTL" status ;;
  -h|--help|help) usage ;;
  -*)        exec python3 "$POOLCTL" setup "$@" ;;
  *)         usage; exit 2 ;;
esac
