#!/bin/sh
set -eu
cd "$(dirname "$0")"
if command -v apt-get >/dev/null 2>&1; then
    sudo apt-get update
    sudo apt-get install -y python3 python3-venv git python3-pyatspi xdotool
fi
if ! command -v node >/dev/null || ! node -e 'process.exit(Number(process.versions.node.split(".")[0])>=22?0:1)'; then
    echo 'Node.js 22.12+ and npm are needed to build the web bundle.'
    exit 1
fi
python3 install.py "$@"
