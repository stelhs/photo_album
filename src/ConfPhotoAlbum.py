from ConfParser import *


class ConfPhotoAlbum(ConfParser):
    def __init__(s):
        super().__init__()
        s.addConfig('photoalbum', 'photoalbum.conf')
