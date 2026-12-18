from Syslog import *
from HttpServer import *
from Exceptions import *


class Ui():
    def __init__(s, pa):
        s.pa = pa
        s.conf = pa.conf
        s.log = Syslog("Ui")
        conf = s.conf.photoalbum

        s.httpServer = HttpServer(conf['web_host'],
                                  conf['web_port'],
                                  conf['web_www'],
                                  serverCertFile=conf.get('web_cert_file'),
                                  serverKeyFile=conf.get('web_key_file'),
                                  maxBodySize=conf.get('maxUploadSize'))

        s.httpHandlers = Ui.HttpHandlers(s)
        s.shareHandlers = Ui.ShareHandlers(s)


    def __repr__(s):
        text = "Ui\n"
        text += "\t%s\n" % s.httpServer
        return text


from Ui_HttpHandlers import UiHttpHandlers
Ui.HttpHandlers = UiHttpHandlers

from Ui_ShareHandlers import UiShareHandlers
Ui.ShareHandlers = UiShareHandlers
