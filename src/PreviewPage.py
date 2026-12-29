import os

from HttpServer import Response
from StrontiumTpl import StrontiumTpl, StrontiumTplError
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

    The markup of the page lives in www/preview.html and is filled by
    the server template engine lib/StrontiumTpl.py (21.19): the meta
    tags are the rows of the block "meta", the picture or the player
    are the blocks "photo" and "video", the lines under them are the
    blocks "caption", "text" and "link".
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
    # 12.11: the page of the site when www/preview.html is not readable
    FALLBACK = ('<!DOCTYPE html><html><head><meta charset="utf-8">'
                '<title>{title}</title>'
                '<!-- START BLOCK: meta -->'
                '<meta {attr}="{name}" content="{content}">'
                '<!-- END BLOCK: meta --></head><body>'
                '<!-- START BLOCK: photo --><img src="{src}" alt="{alt}">'
                '<!-- END BLOCK: photo -->'
                '<!-- START BLOCK: video --><video controls poster="{poster}"'
                ' src="{src}"></video><!-- END BLOCK: video -->'
                '<!-- START BLOCK: caption --><div>{text}</div>'
                '<!-- END BLOCK: caption -->'
                '<!-- START BLOCK: text --><div>{text}</div>'
                '<!-- END BLOCK: text -->'
                '<!-- START BLOCK: link -->'
                '<a href="{href}">{text}</a><!-- END BLOCK: link -->'
                '</body></html>')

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
        """The absolute address of the site for the links of the page.

        The public address of the site (web_public_url of
        configs/http_server.conf, 19.10) wins when it is set: a link
        preview must point at the name the messenger can reach, not at
        the local port the request came through. Without it the address
        is the one the request came to (the Host header and the scheme
        of the server or of the reverse proxy: X-Forwarded-Proto).

        Args:
            conn (HttpServer.Connection): the client connection: the
                request headers and the answer.
        Returns:
            str: "https://album.sr90.org" or, as the request came,
                "http://sr90.org:4080".
        """
        publicUrl = s.publicUrl()
        if publicUrl:
            return publicUrl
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
        # 19.10: the site behind a reverse proxy with TLS: the proxy
        # tells the scheme of the request it took
        try:
            forwarded = str(conn.headerOr('X-Forwarded-Proto', '') or '')
            if forwarded.split(',')[0].strip().lower() == 'https':
                scheme = 'https'
        except Exception:
            pass
        if not host:
            try:
                host = str(s.pa.ui.httpServer.addr()).split('://', 1)[1]
            except Exception:
                host = str(s.conf.photoalbum.get('web_host') or 'localhost')
        return "%s://%s" % (scheme, host)

    def publicUrl(s):
        """The public address of the site from the configuration (19.10).

        web_public_url of configs/http_server.conf; the UI object knows
        it (Ui.publicUrl), the tests of the storage run without the UI
        and read the setting themselves.

        Returns:
            str: "https://album.sr90.org", "" when the site has no name
                of its own.
        """
        try:
            if s.pa.ui is not None:
                return s.pa.ui.publicUrl()
        except Exception:
            pass
        return publicSiteUrl(s.conf.photoalbum.get('web_public_url'))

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

    def metaRows(s, fields):
        """The rows of the meta tags of the page (the block "meta").

        Args:
            fields (dict): title, description, url, type, image and image
                sizes, video and its sizes and type, site (the site name).
        Returns:
            list: the rows: {attr, name, content} of every meta tag in
                the order they go to the page.
        """
        rows = []
        rows.append({'attr': 'name', 'name': 'description',
                     'content': fields.get('description') or ''})
        rows.append({'attr': 'property', 'name': 'og:site_name',
                     'content': fields.get('site') or PreviewPage.SITE_NAME})
        rows.append({'attr': 'property', 'name': 'og:title',
                     'content': fields.get('title') or ''})
        rows.append({'attr': 'property', 'name': 'og:description',
                     'content': fields.get('description') or ''})
        rows.append({'attr': 'property', 'name': 'og:url',
                     'content': fields.get('url') or ''})
        rows.append({'attr': 'property', 'name': 'og:type',
                     'content': fields.get('type') or 'website'})
        if fields.get('image'):
            rows.append({'attr': 'property', 'name': 'og:image',
                         'content': fields['image']})
            if fields.get('imageWidth'):
                rows.append({'attr': 'property', 'name': 'og:image:width',
                             'content': fields['imageWidth']})
            if fields.get('imageHeight'):
                rows.append({'attr': 'property', 'name': 'og:image:height',
                             'content': fields['imageHeight']})
            rows.append({'attr': 'name', 'name': 'twitter:card',
                         'content': 'summary_large_image'})
            rows.append({'attr': 'name', 'name': 'twitter:image',
                         'content': fields['image']})
        if fields.get('video'):
            rows.append({'attr': 'property', 'name': 'og:video',
                         'content': fields['video']})
            rows.append({'attr': 'property', 'name': 'og:video:type',
                         'content': fields.get('videoType') or 'video/mp4'})
            if fields.get('videoWidth'):
                rows.append({'attr': 'property', 'name': 'og:video:width',
                             'content': fields['videoWidth']})
            if fields.get('videoHeight'):
                rows.append({'attr': 'property', 'name': 'og:video:height',
                             'content': fields['videoHeight']})
            if fields.get('videoDuration'):
                rows.append({'attr': 'property', 'name': 'og:video:duration',
                             'content': int(fields['videoDuration'])})
        result = []
        for row in rows:
            content = s.escape(row.get('content'))
            if not content:
                continue
            result.append({'attr': row['attr'], 'name': row['name'],
                           'content': content})
        return result

    def render(s, fields):
        """Fills the page template (www/preview.html) with the data.

        The template is filled by the server template engine
        lib/StrontiumTpl.py (21.19): the marks of the page are the
        title, the rows of the meta tags are the block "meta", the
        picture and the player are the blocks "photo" and "video", the
        lines under them are "caption", "text" and "link".

        Args:
            fields (dict): template (the file of the template), title,
                description, meta (the rows of metaRows), photo ({src,
                alt}), video ({src, poster}), caption, text, link ({href,
                text}).
        Returns:
            bytes: the HTML page in UTF-8.
        """
        path = fields.get('template') or s.templatePath()
        tpl = StrontiumTpl()
        try:
            tpl.openFile(path)
        except StrontiumTplError as e:
            s.log.err("can't open the preview template %s: %s" % (path, e))
            tpl.openBuffer(PreviewPage.FALLBACK)
        tpl.assign(None, {'title': s.escape(fields.get('title'))})
        for row in (fields.get('meta') or []):
            tpl.assign('meta', row)
        photo = fields.get('photo')
        if photo and photo.get('src'):
            tpl.assign('photo', {'src': s.escape(photo.get('src')),
                                 'alt': s.escape(photo.get('alt') or
                                                 fields.get('title'))})
        video = fields.get('videoTag')
        if video and video.get('src'):
            tpl.assign('video', {'src': s.escape(video.get('src')),
                                 'poster': s.escape(video.get('poster'))})
        if fields.get('caption'):
            tpl.assign('caption', {'text': s.escape(fields['caption'])})
        if fields.get('text'):
            tpl.assign('text', {'text': s.escape(fields['text'])})
        link = fields.get('link')
        if link and link.get('href'):
            tpl.assign('link', {'href': s.escape(link.get('href')),
                                'text': s.escape(link.get('text') or
                                                 'Открыть')})
        return tpl.result().encode('utf-8')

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
                  'site': PreviewPage.SITE_NAME,
                  'caption': title, 'text': description}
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
            fields['videoTag'] = {'src': fileUrl, 'poster': poster}
        else:
            fields['image'] = fileUrl
            if width and height:
                fields['imageWidth'] = width
                fields['imageHeight'] = height
            fields['photo'] = {'src': fileUrl, 'alt': title}
        fields['meta'] = s.metaRows(fields)
        return s.pageResponse(fields)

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
                  'site': PreviewPage.SITE_NAME,
                  'caption': title, 'text': ', '.join(parts),
                  'link': {'href': pageUrl, 'text': 'Открыть папку'}}
        if photoUrl:
            fields['photo'] = {'src': photoUrl, 'alt': title}
        fields['meta'] = s.metaRows(fields)
        return s.pageResponse(fields)

    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
