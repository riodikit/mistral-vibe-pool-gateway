#!/bin/bash
# mis2a - watch the Mistral Vibe pool gateway from a terminal.
# Install once:  ln -sf "$HOME/mistral-gateway/mis2a.sh" "$HOME/.local/bin/mis2a"
# Locates mis2a.py next to this script, following symlinks.
SELF=$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$0")
exec python3 "$(dirname "$SELF")/mis2a.py" "$@"
