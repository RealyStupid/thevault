#!/bin/sh

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
MANAGER="$SCRIPT_DIR/../crypto/bitcoin/bitcoin_manager.py"

if ! command -v python3 >/dev/null 2>&1; then
    printf '%s\n' "python3 is required to run the Bitcoin manager." >&2
    exit 1
fi

exec python3 "$MANAGER"
