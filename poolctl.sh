#!/bin/bash
# poolctl - share the Mistral Vibe $150 allowance with other agents (Hermes, OpenCode, ...)
# Install once:  ln -sf "$HOME/mistral-gateway/poolctl.sh" "$HOME/.local/bin/poolctl"
# Locates poolctl.py next to this script, following symlinks, so the checkout can
# live anywhere (not only ~/mistral-gateway).
SELF=$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$0")
exec python3 "$(dirname "$SELF")/poolctl.py" "$@"
