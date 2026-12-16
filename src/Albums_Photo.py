import os
import io
import uuid
from Exceptions import *
from common import *

class Photo():
    def __init__(s, album, id, file, origName, mime, size,
                 width=None, height=None, added=None, thumb=None,
                 description=''):
        s.album = album
        s._id = str(id)
        s._file = file
        s._origName = origName
        s._mime = mime
        s._size = size
        s._width = width
        s._height = height
        s._added = added if added else now()
        s._thumb = thumb
        s._description = description or ''


    def id(s):
        return s._id


    def fileName(s):
        return s._file


    def filePath(s):
        return "%s/%s" % (s.album.dirPath(), s._file)


    def thumbPath(s):
        if not s._thumb:
            return None
        return "%s/%s" % (s.album.thumbDirPath(), os.path.basename(s._thumb))


    def origName(s):
        return s._origName


    def mime(s):
        return s._mime


    def description(s):
        return s._description


    def setDescription(s, description):
        s._description = str(description).strip() if description else ''


    def size(s):
        return s._size


    def width(s):
        return s._width


    def height(s):
        return s._height


    def added(s):
        return s._added


    def hasThumb(s):
        if not s._thumb:
            return False
        return os.path.isfile(s.thumbPath())


    def toDict(s):
        return {'id': s._id,
                'file': s._file,
                'origName': s._origName,
                'mime': s._mime,
                'size': s._size,
                'width': s._width,
                'height': s._height,
                'added': s._added,
                'thumb': s._thumb,
                'description': s._description}


    def publicDict(s, thumbSize=None):
        albumId = s.album.id()
        return {'id': s._id,
                'name': s._origName,
                'width': s._width,
                'height': s._height,
                'size': s._size,
                'added': s._added,
                'description': s._description,
                'url': "/api/album/%s/photo/%s" % (albumId, s._id),
                'thumb': "/api/album/%s/photo/%s?size=thumb" % (albumId, s._id)}


    def __repr__(s):
        return "Photo %s/%s (%s)" % (s.album.id(), s._id, s._origName)
