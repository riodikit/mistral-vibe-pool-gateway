#!/bin/sh
# Rebuild the React panel and install it where ui/server.py serves it.
#
# The build output is written straight into ../dist so the running panel needs no
# restart: server.py reads dist/ from disk per request, and asset names are
# content-hashed, so a rebuild is picked up on the next page load.
set -eu
cd "$(dirname "$0")"
npm ci --no-fund --no-audit
npm run build
echo
echo "built -> $(cd .. && pwd)/dist"
echo "open   -> http://127.0.0.1:8789/app"
