#!/bin/sh
# Storage synchronisation: rsync over SSH (the client role only).
# Parameters (role, host, user, port, storagePath, localPath, sshKey,
# includeVideo, excludes) are set in configs/photoalbum.conf, section "sync".
cd "$(dirname "$0")/.." || exit 1
exec python3 tools/sync_cli.py "$@"
