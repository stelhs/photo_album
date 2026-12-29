from Syslog import *
from HttpServer import *
from Exceptions import *


class Ui():
    """The HTTP front of the application (19.x, 24.x).

    Creates the HTTP server of the project, fills the shared templates
    and static files, registers the API handlers (UiHttpHandlers) and
    the public share handlers (UiShareHandlers); keeps the security
    counters of the status page and the login throttling.
    """
    def __init__(s, pa):
        """Creates the object.

        Args:
            pa (Application): the application object: config, log, users,
                             albums, status and the UI
        """
        s._name = 'ui'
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

        # 13.9.2: the address of the site and the key of the storage
        # for the sync client (it reads them over its SSH channel and
        # asks for actualization with POST /api/actualize/request)
        scheme = 'https' if (conf.get('web_cert_file') and
                             conf.get('web_key_file')) else 'http'
        # 19.10: the public address of the site (web_public_url), when it
        # is set: the links of the pages and the address of the sync
        # request use it instead of the address the site was opened by
        publicUrl = s.publicUrl()
        if publicUrl.startswith('https://'):
            scheme = 'https'
        s.pa.externalChanges.setServer(conf['web_port'], scheme, publicUrl)

        s.httpHandlers = Ui.HttpHandlers(s)
        s.shareHandlers = Ui.ShareHandlers(s)
        # 17.9: while a blocking task runs, every other request is
        # answered at once with the maintenance error
        s.httpHandlers.enableMaintenance()

        # 21.3.1: CSRF protection for changing requests; a login form
        # without JS is checked by Origin/Referer only
        s.httpServer.setCsrfProtect(True, exempt=['/api/login'])
        s.httpServer.setSecurityCb(s.securityEvent)

        # 21.3.2, D36: Secure cookie flag behind a TLS proxy
        secure = str(conf.get('secureCookies', 'auto')).strip().lower()
        if secure in ('1', 'true', 'yes', 'on'):
            HttpServer.secureCookies = True
        elif secure in ('0', 'false', 'no', 'off'):
            HttpServer.secureCookies = False

    def name(s):
        return s._name

    def publicUrl(s):
        """The public address of the site from the configuration (19.10).

        configs/http_server.conf: "web_public_url" (for example
        "https://album.sr90.org"). It is needed when the site is opened
        by another address: through a reverse proxy on 443, by a local
        IP, by the old name and port. Every absolute link the pages give
        out (the copy buttons of the viewer, the public share link, the
        og-tags of the link preview) is built from it; empty (the
        default) means "as the request came".

        Returns:
            str: "https://album.sr90.org" without a trailing slash, or
                "" when the public address is not set.
        """
        return publicSiteUrl(s.conf.photoalbum.get('web_public_url'))


    def securityEvent(s, kind, detail=''):
        """Returns the security event.

        Args:
            kind (str): the kind of media: "photo", "video" or None for both
            detail (dict): the extra fields of the record
        """
        # 21.6.1: security events are written to audit and shown in
        # the status page
        handlers = getattr(s, 'httpHandlers', None)
        if handlers is not None:
            handlers.securityEvent(kind, detail)
        try:
            s.pa.audit.log(None, 'securityEvent', str(kind),
                           details={'kind': str(kind),
                                    'detail': str(detail)[:200]})
        except Exception as e:
            s.log.err("can't audit security event: %s" % e)


    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())


from Ui_HttpHandlers import UiHttpHandlers
Ui.HttpHandlers = UiHttpHandlers

from Ui_ShareHandlers import UiShareHandlers
Ui.ShareHandlers = UiShareHandlers
