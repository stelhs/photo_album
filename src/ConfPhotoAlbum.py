from ConfParser import *


class ConfPhotoAlbum(ConfParser):
    """The configuration of the photo album (7.x).

    Reads configs/photoalbum.conf (JSON with #-comments) through the
    project ConfParser and keeps the settings of the whole application
    in one dictionary (storageDir, web_port, limits, sync, ...).
    """
    def __init__(s):
        s._name = 'config'
        super().__init__()
        s.addConfig('photoalbum', 'photoalbum.conf')

    def name(s):
        return s._name



    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
