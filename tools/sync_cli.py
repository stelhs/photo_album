#!/usr/bin/env python3
# Synchronisation script: storage actualisation and one Unison over SSH
# (two equal peers), see todo.txt section 10. Progress and result are
# written to storage/.cache/status.json and visible on the status page.
import os
import sys
import time

rootDir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(rootDir, 'lib'))
sys.path.insert(0, os.path.join(rootDir, 'src'))

from PhotoAlbum import PhotoAlbum


def main():
    pa = PhotoAlbum(startUi=False)
    try:
        pa.status.startSync()
    except Exception as e:
        print("Can't start sync: %s" % e)
        return 1
    while pa.status.isRunning():
        time.sleep(0.5)
    state = pa.status.state()
    task = state.get('task') or {}
    print(task.get('message', ''))
    for warning in task.get('warnings', []):
        print("warning: %s" % warning)
    lastSync = state.get('lastSync') or {}
    if task.get('state') == 'done':
        print("Sync finished: copied %d, deleted %d, conflicts %d" % (
              lastSync.get('copied', 0), lastSync.get('deleted', 0),
              len(lastSync.get('conflicts', []))))
        return 0
    print("Sync error: %s" % (task.get('error') or 'unknown error'))
    return 1


if __name__ == '__main__':
    sys.exit(main())
