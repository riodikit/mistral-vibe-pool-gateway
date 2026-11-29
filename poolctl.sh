#!/bin/bash
# poolctl - share the Mistral Vibe $150 allowance with other agents (Hermes, OpenCode, ...)
# Install once:  ln -sf "$HOME/mistral-gateway/poolctl.sh" "$HOME/.local/bin/poolctl"
exec python3 "$HOME/mistral-gateway/poolctl.py" "$@"
