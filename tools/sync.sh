#!/bin/sh
# Storage synchronisation: actualization + Unison over SSH (todo.txt 10.3).
# Parameters (host, user, storagePath, sshKey, excludes) are set in
# configs/photoalbum.conf, section "sync".
cd "$(dirname "$0")/.." || exit 1
exec python3 tools/sync_cli.py "$@"
