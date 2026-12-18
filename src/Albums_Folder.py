import os
import json
import threading
from Exceptions import *
from common import *


class AlbumsFolder():
    # One directory of the albums tree. Its place on disk is a path of
    # latin slug directory names relative to storage/albums. Displayed
    # name, description, tags and share token are stored in optional
    # metadata.json inside the directory and are kept in memory here.
    def __init__(s, albums, path, meta=None):
        s.albums = albums
        s.pa = albums.pa
        s.conf = albums.conf
        s.log = albums.log
        s._path = path
        s._lock = threading.RLock()
        s._name = os.path.basename(path) if path else ''
        s._description = ''
        s._tags = []
        s._shareToken = None
        s.links = {}  # link name -> blob file name
        if isinstance(meta, dict):
            s.loadMeta(meta)

    def loadMeta(s, data):
        if data.get('name') is not None:
            s._name = str(data.get('name'))
        if data.get('description') is not None:
            s._description = str(data.get('description'))
        if data.get('tags') is not None:
            s._tags = [str(t).strip()
                       for t in data.get('tags', []) if str(t).strip()]
        s._shareToken = data.get('shareToken') or None

    def metaDict(s):
        return {'name': s._name,
                'description': s._description,
                'tags': list(s._tags),
                'shareToken': s._shareToken}

    def path(s):
        return s._path

    def setPath(s, path):
        s._path = path

    def parentPath(s):
        if '/' in s._path:
            return s._path.rsplit('/', 1)[0]
        return ''

    def dirName(s):
        return os.path.basename(s._path)

    def absPath(s):
        return "%s/%s" % (s.albums.dirPath(), s._path)

    def metaPath(s):
        return "%s/metadata.json" % s.absPath()

    def name(s):
        return s._name

    def setName(s, name):
        with s._lock:
            s._name = str(name)

    def description(s):
        return s._description

    def setDescription(s, description):
        with s._lock:
            s._description = str(description)

    def tags(s):
        return list(s._tags)

    def setTags(s, tags):
        with s._lock:
            s._tags = s.albums.normalizeTags(tags)

    def shareToken(s):
        return s._shareToken

    def setShareToken(s, token):
        with s._lock:
            s._shareToken = token

    def saveMeta(s):
        # Write metadata.json atomically. Only folder metadata.json is
        # written here; links are the filesystem itself.
        with s._lock:
            path = s.metaPath()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            s.albums.writeJson(path, s.metaDict())

    def linkHash(s, linkName):
        blobName = s.links.get(linkName)
        if not blobName:
            return None
        return blobName.split('.')[0]

    def blobHashes(s):
        return [name.split('.')[0] for name in s.links.values()]

    def hasBlob(s, blobName):
        return blobName in s.links.values()

    def __repr__(s):
        return "Folder %s (%s, %d links)" % (s._path, s._name, len(s.links))
