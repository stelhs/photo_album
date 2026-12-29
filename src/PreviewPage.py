import os

from HttpServer import Response
from Exceptions import *
from common import *


class PreviewPage():
    """Open Graph pages for the link previews of messengers (12.11).

    Telegram, Viber, WhatsApp and the other messengers draw a link
    preview from the Open Graph meta tags of the page: they fetch the URL
    with their own crawler (no JavaScript runs) and read og:title,
    og:description, og:image and og:video. The site itself is a SPA, so
    a crawler gets a small server-rendered page instead:

      * the direct address of a blob (/photos/<hash>.<ext>): a photo
        becomes a photo preview in the chat, a video becomes a playable
        video preview (og:video with the poster of the video);
      * a public share link (/s/<token>[/<path>]): the name of the
        shared folder, its description and its cover.

    Nothing here needs a session: the secret of both addresses is the
    256-bit hash (the blob) or the share token (the folder). A browser
    keeps getting the file itself from /photos/... (so <img> and <video>
    of the pages keep working) and the usual page from /s/...
    """
    # 12.11: the crawlers of the messengers (a part of the name is enough:
    # "TelegramBot (like TwitterBot)", "WhatsApp/2.23...", "Viber/..."):
    # they get the server-rendered page with the Open Graph tags
    CRAWLERS = ('telegrambot', 'twitterbot', 'facebookexternalhit',
                'whatsapp', 'viber', 'slackbot', 'discordbot', 'skypeuri',
                'linkedinbot', 'pinterest', 'quora link preview',
                'outbrain', 'redditbot', 'embedly', 'w3c_validator',
                'applebot', 'yandexbot', 'googlebot', 'bingbot',
                'duckduckbot', 'msnbot', 'mailru', 'sogou')
    SITE_NAME = 'Фотоальбом'

    def __init__(s, pa):
        """Binds the page builder to the application.

        Args:
            pa (Application): the application (config, albums, log).
        Returns:
            PreviewPage: the new page builder.
        """
        s._name = 'preview'
        s.pa = pa
        s.conf = pa.conf
        s.albums = pa.albums
        s.blobs = pa.albums.blobs
        s.log = pa.log

    def name(s):
        return s._name

    def templatePath(s):
        """The file of the page template.

        Returns:
            str: "<www>/preview.html".
        """
        return "%s/preview.html" % s.conf.photoalbum['web_www']

    def origin(s, conn):
        """The absolute address of the site as the request came to it.

        Args:
            conn (HttpServer.Connection): the client connection: the
                request headers and the answer.
        Returns:
            str: "http://sr90.org:4080" (or https, when the server runs
                with TLS).
        """
        host = ''
        try:
            host = str(conn.headerOr('Host', '') or '').strip()
        except Exception:
            host = ''
        scheme = 'http'
        try:
            if str(s.pa.ui.httpServer.addr()).startswith('https'):
                scheme = 'https'
        except Exception:
            pass
        if not host:
            try:
                host = str(s.pa.ui.httpServer.addr()).split('://', 1)[1]
            except Exception:
                host = str(s.conf.photoalbum.get('web_host') or 'localhost')
        return "%s://%s" % (scheme, host)

    def userAgent(s, conn):
        """The User-Agent of the request in lower case.

        Args:
            conn (HttpServer.Connection): the client connection.
        Returns:
            str: the agent ("telegrambot (like twitterbot)"), "" when the
                header is absent.
        """
        try:
            return str(conn.headerOr('User-Agent', '') or '').lower()
        except Exception:
            return ''

    def accept(s, conn):
        """The Accept header of the request in lower case.

        Args:
            conn (HttpServer.Connection): the client connection.
        Returns:
            str: the accepted types ("text/html,application/xhtml+xml...").
        """
        try:
            return str(conn.headerOr('Accept', '') or '').lower()
        except Exception:
            return ''

    def isCrawler(s, conn):
        """Whether the request is a link-preview crawler of a messenger.

        Args:
            conn (HttpServer.Connection): the client connection.
        Returns:
            bool: True for Telegram, Viber, WhatsApp, Twitter, Facebook
                and the other robots of the list; also for a search
                engine robot.
        """
        agent = s.userAgent(conn)
        if not agent:
            return False
        for bot in PreviewPage.CRAWLERS:
            if bot in agent:
                return True
        return False

    def wantsPage(s, conn, args=None):
        """Whether a blob address should answer with the preview page.

        The file itself is given to <img> and <video> of the pages (their
        Accept is image/* or video/*), to a download (?download=1) and to
        the tools without a browser (no Accept at all); the preview page
        goes to the crawlers of the messengers and to a browser tab (a
        person who opened the link).

        Args:
            conn (HttpServer.Connection): the client connection.
            args (dict): the parameters of the request (raw=1 and
                download=1 are asked without the page).
        Returns:
            bool: True when the HTML page with the Open Graph tags is
                to be sent instead of the file.
        """
        args = args or {}
        if str(args.get('raw') or '') in ('1', 'true'):
            return False
        if str(args.get('download') or '') in ('1', 'true'):
            return False
        accept = s.accept(conn)
        if accept:
            first = accept.split(',')[0].strip()
            if first.startswith(('image/', 'video/', 'audio/',
                                 'application/')):
                # an <img> or a <video> of a page: the file itself
                return False
        if s.isCrawler(conn):
            # the crawler of a messenger builds the link preview
            return True
        return 'text/html' in accept

    def escape(s, text):
        """Escapes a text for HTML and for a meta tag value.

        Args:
            text (str): the text.
        Returns:
            str: the text without <, >, & and quotes.
        """
        value = str(text or '')
        value = value.replace('&', '&amp;').replace('<', '&lt;')
        value = value.replace('>', '&gt;').replace('"', '&quot;')
        value = value.replace("'", '&#39;')
        return ' '.join(value.split())

    def metaTags(s, fields):
        """The Open Graph and Twitter meta tags of the page.

        Args:
            fields (dict): title, description, url, type, image and image
                sizes, video and its sizes and type, site (the site name).
        Returns:
            str: the meta tags, one per line.
        """
        rows = []
        rows.append(s.metaLine('name', 'description',
                               fields.get('description') or ''))
        rows.append(s.metaLine('property', 'og:site_name',
                               fields.get('site') or PreviewPage.SITE_NAME))
        rows.append(s.metaLine('property', 'og:title',
                               fields.get('title') or ''))
        rows.append(s.metaLine('property', 'og:description',
                               fields.get('description') or ''))
        rows.append(s.metaLine('property', 'og:url', fields.get('url') or ''))
        rows.append(s.metaLine('property', 'og:type',
                               fields.get('type') or 'website'))
        if fields.get('image'):
            rows.append(s.metaLine('property', 'og:image',
                                   fields['image']))
            if fields.get('imageWidth'):
                rows.append(s.metaLine('property', 'og:image:width',
                                       fields['imageWidth']))
            if fields.get('imageHeight'):
                rows.append(s.metaLine('property', 'og:image:height',
                                       fields['imageHeight']))
            rows.append(s.metaLine('name', 'twitter:card',
                                   'summary_large_image'))
            rows.append(s.metaLine('name', 'twitter:image',
                                   fields['image']))
        if fields.get('video'):
            rows.append(s.metaLine('property', 'og:video',
                                   fields['video']))
            rows.append(s.metaLine('property', 'og:video:type',
                                   fields.get('videoType') or 'video/mp4'))
            if fields.get('videoWidth'):
                rows.append(s.metaLine('property', 'og:video:width',
                                       fields['videoWidth']))
            if fields.get('videoHeight'):
                rows.append(s.metaLine('property', 'og:video:height',
                                       fields['videoHeight']))
            if fields.get('videoDuration'):
                rows.append(s.metaLine('property', 'og:video:duration',
                                       int(fields['videoDuration'])))
        return "\n".join(row for row in rows if row)

    def metaLine(s, kind, name, value):
        """One meta tag.

        Args:
            kind (str): "name" or "property".
            name (str): the name of the tag.
            value (str): its value.
        Returns:
            str: the tag or "" when the value is empty.
        """
        text = s.escape(value)
        if not text:
            return ''
        return '        <meta %s="%s" content="%s">' % (kind, name, text)

    def render(s, fields):
        """Fills the page template (www/preview.html).

        Args:
            fields (dict): template, title, description, meta, body.
        Returns:
            bytes: the HTML page in UTF-8.
        """
        path = fields.get('template') or s.templatePath()
        try:
            text = fileGetContent(path)
        except FileError as e:
            s.log.err("can't read the preview template %s: %s" % (path, e))
            text = ("<!DOCTYPE html><html><head><meta charset=\"utf-8\">"
                    "<title>{title}</title>{meta}</head>"
                    "<body>{body}</body></html>")
        text = text.replace('{title}', s.escape(fields.get('title')))
        text = text.replace('{description}',
                            s.escape(fields.get('description')))
        text = text.replace('{meta}', str(fields.get('meta') or ''))
        text = text.replace('{body}', str(fields.get('body') or ''))
        return text.encode('utf-8')

    def pageResponse(s, fields):
        """The HTTP answer with the preview page.

        Args:
            fields (dict): see render(); url is also used for the
                og:url tag.
        Returns:
            HttpServer.Response: the HTML page (never cached: a link
                preview is fetched once, the storage may change).
        """
        body = s.render(fields)
        return Response(body, "text/html; charset=utf-8",
                        headers=["Cache-Control: no-cache"])

    def fileTitle(s, meta, blobName):
        """The name of a media file for the preview page.

        Args:
            meta (dict): the metadata of the blob.
            blobName (str): the blob file name ("<hash>.jpg").
        Returns:
            str: the original name of the file or "Фото" / "Видео".
        """
        name = str(meta.get('origName') or '').strip()
        if name:
            return name
        kind = meta.get('kind') or 'photo'
        return 'Видео' if kind == 'video' else 'Фото'

    def fileDescription(s, meta, kind):
        """The description of a media file for the preview page.

        Args:
            meta (dict): the metadata of the blob.
            kind (str): "photo" or "video".
        Returns:
            str: the description, the tags and the size of the frame.
        """
        parts = []
        description = str(meta.get('description') or '').strip()
        if description:
            parts.append(description)
        tags = [str(tag).strip() for tag in (meta.get('tags') or [])
                if str(tag).strip()]
        if tags:
            parts.append(' '.join('#%s' % tag for tag in tags))
        width = meta.get('width')
        height = meta.get('height')
        if width and height:
            parts.append('%s×%s' % (width, height))
        duration = meta.get('duration')
        if kind == 'video' and duration:
            parts.append('видео %d с' % int(duration))
        return ', '.join(parts)

    def blobPage(s, hash, blobName, conn):
        """The preview page of a blob (/photos/<hash>.<ext>) (12.11).

        A photo becomes a photo preview in a messenger, a video becomes a
        playable video preview (og:video with the mp4 and its poster). A
        file a browser cannot play gets the poster and the name only.

        Args:
            hash (str): the sha256 hash of the blob.
            blobName (str): the blob file name ("<hash>.jpg").
            conn (HttpServer.Connection): the client connection.
        Returns:
            HttpServer.Response: the HTML page with the Open Graph tags.
        """
        kind = s.blobs.kindOfBlob(blobName)
        meta = s.blobs.meta(hash, kind=kind)
        origin = s.origin(conn)
        ext = os.path.splitext(blobName)[1].lstrip('.').lower()
        fileUrl = "%s/photos/%s?raw=1" % (origin, blobName)
        pageUrl = "%s/photos/%s" % (origin, blobName)
        title = s.fileTitle(meta, blobName)
        description = s.fileDescription(meta, kind)
        width = meta.get('width')
        height = meta.get('height')
        mime = str(meta.get('mime') or s.blobs.mimeByExt(ext) or '')
        fields = {'title': title, 'description': description,
                  'url': pageUrl, 'type': 'website',
                  'site': PreviewPage.SITE_NAME}
        body = []
        if kind == 'video':
            fields['type'] = 'video.other'
            poster = "%s/posters/%s.jpg" % (origin, hash)
            fields['image'] = poster
            if width and height:
                fields['imageWidth'] = width
                fields['imageHeight'] = height
            if meta.get('duration'):
                fields['videoDuration'] = meta.get('duration')
            playable = (ext in ('mp4', 'm4v', 'mov', 'webm') and
                        not meta.get('unknownContainer'))
            if playable:
                fields['video'] = fileUrl
                fields['videoType'] = mime or 'video/mp4'
                if width and height:
                    fields['videoWidth'] = width
                    fields['videoHeight'] = height
            body.append('            <video controls playsinline '
                        'poster="%s" src="%s"></video>' % (
                            s.escape(poster), s.escape(fileUrl)))
        else:
            fields['image'] = fileUrl
            if width and height:
                fields['imageWidth'] = width
                fields['imageHeight'] = height
            body.append('            <img src="%s" alt="%s">' % (
                s.escape(fileUrl), s.escape(title)))
        body.append(s.textHtml(title, description))
        fields['meta'] = s.metaTags(fields)
        fields['body'] = "\n".join(body)
        return s.pageResponse(fields)

    def textHtml(s, title, description, link=None, linkTitle=''):
        """The text lines under the media of the preview page.

        Args:
            title (str): the name of the file or of the folder.
            description (str): the line under the name.
            link (str or None): where the "open the album" link leads.
            linkTitle (str): the text of the link.
        Returns:
            str: the HTML of the text lines.
        """
        rows = []
        if title:
            rows.append('            <div class="preview_title">%s</div>' %
                        s.escape(title))
        if description:
            rows.append('            <div class="preview_text">%s</div>' %
                        s.escape(description))
        if link:
            rows.append('            <a class="preview_link" href="%s">%s'
                        '</a>' % (s.escape(link),
                                  s.escape(linkTitle or 'Открыть')))
        return "\n".join(rows)

    def sharePage(s, token, album, relPath, conn):
        """The preview page of a public share link (12.11).

        Args:
            token (str): the share token of the folder.
            album (Album): the shared root album.
            relPath (str): the slug path inside the shared folder ("" for
                the root of the share).
            conn (HttpServer.Connection): the client connection.
        Returns:
            HttpServer.Response: the HTML page with the Open Graph tags
                or None when the folder is not visible by the link.
        """
        try:
            data = s.albums.publicAlbumDict(album, relPath, offset=0,
                                            limit=1)
        except (FolderNotFound, AlbumError):
            return None
        origin = s.origin(conn)
        title = str(data.get('name') or '').strip() or 'Фотоальбом'
        description = str(data.get('description') or '').strip()
        parts = []
        if description:
            parts.append(description)
        photos = data.get('photosTotal') or len(data.get('photos') or [])
        videos = data.get('videosTotal') or len(data.get('videos') or [])
        if photos:
            parts.append('%d фото' % photos)
        if videos:
            parts.append('%d видео' % videos)
        if not parts:
            parts.append('Общая папка фотоальбома')
        folderPath = str(data.get('path') or '')
        rel = str(data.get('path') or '')
        if folderPath and album.path():
            rel = folderPath[len(album.path()):].strip('/')
        photoUrl = ''
        rows = data.get('photos') or []
        for row in rows:
            if row.get('preview') or row.get('thumb'):
                photoUrl = row.get('preview') or row.get('thumb') or ''
                break
        if not photoUrl:
            for row in (data.get('videos') or []):
                if row.get('poster'):
                    photoUrl = row['poster']
                    break
        if not photoUrl and data.get('cover'):
            photoUrl = data['cover']
        if photoUrl and photoUrl.startswith('/'):
            photoUrl = origin + photoUrl
        pageUrl = "%s/s/%s" % (origin, token)
        if rel:
            pageUrl += "/" + rel
        fields = {'title': title, 'description': ', '.join(parts),
                  'url': pageUrl, 'type': 'website', 'image': photoUrl,
                  'site': PreviewPage.SITE_NAME}
        body = []
        if photoUrl:
            body.append('            <img src="%s" alt="%s">' % (
                s.escape(photoUrl), s.escape(title)))
        body.append(s.textHtml(title, fields['description'], pageUrl,
                               'Открыть папку'))
        fields['meta'] = s.metaTags(fields)
        fields['body'] = "\n".join(body)
        return s.pageResponse(fields)

    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
