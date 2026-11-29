#!/usr/bin/env bash
# Simpan Vibe API Key ke gateway.env lalu restart gateway.
# Pakai: ./set-key.sh          (diminta lewat prompt, tidak masuk history/ps)
#        ./set-key.sh --force  (timpa key yang ada, tetap lewat prompt)
#
# Key tidak pernah lewat argumen command line: `ps` bisa membacanya.
set -euo pipefail
cd "$(dirname "$0")"
read -rsp "Vibe API Key: " key; echo
[ -n "$key" ] || { echo "kunci kosong, batal" >&2; exit 1; }
VIBE_KEY="$key" python3 poolctl.py install --force "${1:-}"
unset key
