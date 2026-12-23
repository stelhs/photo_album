import os
import json
import threading
from Exceptions import *
from common import *


class AlbumsFolder():
    # One directory of the albums tree. Its place on disk is a path of
    # latin slug directory names relative to storage/albums. Displayed
    # name, description, tags, share token and new optional fields
    # (createdBy, privacy, shareExpired) are stored in metadata.json
    # inside the directory and are kept in memory here.
    PRIVACY_LEVELS = ('public', 'private', 'superPrivate')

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
        s._shareExpired = None
        s._shareSubfolders = True
        s._shareCreatedBy = None
        s._shareCreated = None
        s._createdBy = None
        s._privacy = 'public'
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
        expired = data.get('shareExpired')
        try:
            s._shareExpired = int(expired) if expired is not None else None
        except (TypeError, ValueError):
            s._shareExpired = None
        s._shareSubfolders = bool(data.get('shareSubfolders', True))
        shareCreatedBy = data.get('shareCreatedBy')
        try:
            s._shareCreatedBy = (int(shareCreatedBy)
                                 if shareCreatedBy is not None else None)
        except (TypeError, ValueError):
            s._shareCreatedBy = None
        shareCreated = data.get('shareCreated')
        try:
            s._shareCreated = (int(shareCreated)
                               if shareCreated is not None else None)
        except (TypeError, ValueError):
            s._shareCreated = None
        createdBy = data.get('createdBy')
        try:
            s._createdBy = int(createdBy) if createdBy is not None else None
        except (TypeError, ValueError):
            s._createdBy = None
        privacy = str(data.get('privacy') or 'public')
        if privacy not in AlbumsFolder.PRIVACY_LEVELS:
            privacy = 'public'
        s._privacy = privacy

    def metaDict(s):
        return {'name': s._name,
                'description': s._description,
                'tags': list(s._tags),
                'shareToken': s._shareToken,
                'shareExpired': s._shareExpired,
                'shareSubfolders': s._shareSubfolders,
                'shareCreatedBy': s._shareCreatedBy,
                'shareCreated': s._shareCreated,
                'createdBy': s._createdBy,
                'privacy': s._privacy}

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

    def shareExpired(s):
        return s._shareExpired

    def setShareExpired(s, expired):
        with s._lock:
            if expired is None:
                s._shareExpired = None
            else:
                s._shareExpired = int(expired)

    def shareSubfolders(s):
        return s._shareSubfolders

    def setShareSubfolders(s, value):
        with s._lock:
            s._shareSubfolders = bool(value)

    def shareCreatedBy(s):
        return s._shareCreatedBy

    def setShareCreatedBy(s, value):
        with s._lock:
            s._shareCreatedBy = value

    def shareCreated(s):
        return s._shareCreated

    def setShareCreated(s, value):
        with s._lock:
            s._shareCreated = value

    def createdBy(s):
        return s._createdBy

    def setCreatedBy(s, createdBy):
        with s._lock:
            s._createdBy = createdBy

    def privacy(s):
        return s._privacy

    def setPrivacy(s, privacy):
        privacy = str(privacy or 'public')
        if privacy not in AlbumsFolder.PRIVACY_LEVELS:
            raise AlbumError("invalid privacy level: %s" % privacy)
        with s._lock:
            s._privacy = privacy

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
