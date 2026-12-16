import threading
from Syslog import *
from HttpServer import *
from ConfPhotoAlbum import *
from Task import *
from Users import Users
from Albums import Albums
from Ui import Ui
from Exceptions import *


class PhotoAlbum():
    def __init__(s):
        s.log = Syslog("PhotoAlbum")
        s.conf = ConfPhotoAlbum()
        s.users = Users(s)
        s.albums = Albums(s)
        s.ui = Ui(s)


    def __repr__(s):
        text = "PhotoAlbum\n"
        text += "  users: %d\n" % len(s.users.list)
        text += "  albums: %d\n" % len(s.albums.list)
        return text


    def destroy(s):
        print("destroy\n")
        s.ui.httpServer.destroy()


from Ui_HttpHandlers import UiHttpHandlers
Ui.HttpHandlers = UiHttpHandlers

from Share_HttpHandlers import ShareHttpHandlers
Ui.ShareHandlers = ShareHttpHandlers
