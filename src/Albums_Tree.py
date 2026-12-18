import os
import json
import threading
from Exceptions import *
from common import *


class AlbumsTree():
    # Local derivative backup of the links tree in storage/tree.json.
    # It is rebuilt from the real albums/ directory on every actualization
    # and can be used to restore lost links. It is not a source of truth
    # and is excluded from synchronisation.
    VERSION = 1

    def __init__(s, albums):
        s.albums = albums
        s.pa = albums.pa
        s.log = albums.log
        s.lock = threading.RLock()
        s.data = {'version': AlbumsTree.VERSION,
                  'generated': 0, 'folders': None}
        s.load()

    def filePath(s):
        return s.albums.treeFilePath()

    def load(s):
        path = s.filePath()
        if not os.path.isfile(path):
            return None
        try:
            data = json.loads(fileGetContent(path))
        except (FileError, json.JSONDecodeError, ValueError) as e:
            s.log.err("tree.json is broken: %s" % e)
            try:
                os.replace(path, "%s.broken.%d" % (path, now()))
            except OSError:
                pass
            with s.lock:
                s.data = {'version': AlbumsTree.VERSION,
                          'generated': 0, 'folders': None}
            return None
        if (not isinstance(data, dict) or
                not isinstance(data.get('folders'), dict)):
            s.log.err("tree.json has wrong format")
            with s.lock:
                s.data = {'version': AlbumsTree.VERSION,
                          'generated': 0, 'folders': None}
            return None
        with s.lock:
            s.data = data
        return data

    def build(s, folders):
        rows = {}
        for path, folder in folders.items():
            links = []
            for linkName in sorted(folder.links.keys()):
                links.append({'name': linkName, 'blob': folder.links[linkName]})
            rows[path] = links
        return rows

    def rebuild(s, folders=None):
        # Rebuild tree.json from folder objects. File is written only if
        # folders content really changed.
        if folders is None:
            folders = s.albums.folders
        rows = s.build(folders)
        with s.lock:
            if (rows == s.data.get('folders') and
                    s.data.get('version') == AlbumsTree.VERSION):
                return False
            s.data = {'version': AlbumsTree.VERSION,
                      'generated': now(),
                      'folders': rows}
            s.save()
            return True

    def save(s):
        with s.lock:
            path = s.filePath()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmpName = "%s.tmp" % path
            content = json.dumps(s.data, indent=4, ensure_ascii=False)
            filePutContent(tmpName, content)
            os.replace(tmpName, path)

    def foldersData(s):
        with s.lock:
            data = s.data
        return data.get('folders', {})

    def __repr__(s):
        return "Tree (%d folders)" % len(s.data.get('folders', {}))
