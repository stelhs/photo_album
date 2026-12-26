from ConfParser import *


class ConfPhotoAlbum(ConfParser):
    """The configuration of the photo album (7.x).

    Reads the configs/ directory through the project ConfParser and
    keeps the settings of the whole application in one dictionary
    (storageDir, web_port, limits, sync, ...). The settings are spread
    over several files (7.2):

      * photoalbum.conf    - the storage and the limits of the album;
      * http_server.conf   - the address, the port and the TLS of the
                             HTTP server and the static files;
      * users.conf         - the default user, the sessions and the
                             share links;
      * sync.conf          - the servers to synchronise with.

    Every file is a JSON with #-comments; a file that is absent is
    skipped, so an old single photoalbum.conf with all the keys in it
    keeps working (7.2).
    """
    FILES = ('photoalbum.conf', 'http_server.conf', 'users.conf',
             'sync.conf')

    def __init__(s):
        """Reads the configuration files into one dictionary.

        Returns:
            ConfPhotoAlbum: the new configuration object.
        """
        s._name = 'config'
        super().__init__()
        conf = {}
        for fileName in ConfPhotoAlbum.FILES:
            if not s.hasConfig(fileName):
                continue
            part = s.loadConfig(fileName)
            if not isinstance(part, dict):
                raise ConfParser.Error(
                    "config file %s: a dictionary is expected" % fileName)
            conf.update(part)
        s.photoalbum = conf

    def name(s):
        return s._name

    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
