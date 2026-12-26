#!/usr/bin/env python3
# Sync of the client storage with one server of configs/sync.conf (13.7,
# 13.8, 13.10): actualize, push, pull, actualize. Works only with
# "role": "client" entries of the "sync" section; the server name is the
# first argument (the default server is taken when it is absent).
# Progress and result go to storage/.cache/status.json and are shown in
# "Status".
import os
import sys
import time

rootDir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(rootDir, 'lib'))
sys.path.insert(0, os.path.join(rootDir, 'src'))

from Application import Application


def main():
    server = sys.argv[1] if len(sys.argv) > 1 else None
    pa = Application(startUi=False)
    try:
        pa.status.startSync(server=server)
    except Exception as e:
        print("Can't start sync: %s" % e)
        return 1
    lastMessage = None
    while pa.status.isRunning():
        task = pa.status.state().get('task') or {}
        message = task.get('message') or ''
        if message and message != lastMessage:
            print(message)
            lastMessage = message
        time.sleep(0.5)
    state = pa.status.state()
    task = state.get('task') or {}
    for warning in task.get('warnings', []):
        print("warning: %s" % warning)
    lastSync = state.get('lastSync') or {}
    if task.get('state') == 'done':
        print("Sync finished: downloaded %d files (%s), uploaded %d files "
              "(%s), deleted %d" % (
                  lastSync.get('downloadedFiles', 0),
                  lastSync.get('downloadedBytes', 0),
                  lastSync.get('uploadedFiles', 0),
                  lastSync.get('uploadedBytes', 0),
                  lastSync.get('deleted', 0)))
        return 0
    print("Sync error: %s" % (task.get('error') or 'unknown error'))
    return 1


if __name__ == '__main__':
    sys.exit(main())
