import os
import re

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
    blocks "caption", "description", "info" (the properties of the
    file, 11.18), "text" and "link".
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
    # 11.18: the codec of a video as people read it ("h264" -> "H.264"),
    # the same names as codecLabel in www/js/PhotoViewer_Video.js
    CODEC_LABELS = {'h264': 'H.264', 'hevc': 'H.265', 'vp8': 'VP8',
                    'vp9': 'VP9', 'av1': 'AV1', 'mjpeg': 'MJPEG',
                    'mpeg1video': 'MPEG-1', 'mpeg2video': 'MPEG-2',
                    'mpeg4': 'MPEG-4', 'msmpeg4v2': 'MS MPEG-4',
                    'msmpeg4v3': 'MS MPEG-4', 'wmv1': 'WMV1',
                    'wmv2': 'WMV2', 'wmv3': 'WMV3', 'theora': 'Theora',
                    'flv1': 'FLV1'}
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
                '<!-- START BLOCK: description --><div>{text}</div>'
                '<!-- END BLOCK: description -->'
                '<!-- START BLOCK: info -->'
                '<div>{label}: {value}</div><!-- END BLOCK: info -->'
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

        Only the crawlers of the messengers (TelegramBot, Viber, ...)
        get the server-rendered HTML page with the Open Graph tags: it
        is what they read to draw a link preview. A browser gets the
        file itself - the page is not for people (11.18: the owner
        opens the link of a photo and wants the photo, not a web page).
        The file itself is also given to ?raw=1, ?download=1 and
        ?size=thumb|preview (the image the og:image points to).

        Args:
            conn (HttpServer.Connection): the client connection.
            args (dict): the parameters of the request (raw, download and
                size are asked without the page).
        Returns:
            bool: True when the HTML page with the Open Graph tags is
                to be sent instead of the file.
        """
        args = args or {}
        if str(args.get('raw') or '') in ('1', 'true'):
            return False
        if str(args.get('download') or '') in ('1', 'true'):
            return False
        if str(args.get('size') or '').strip():
            # a thumb or a preview image is an image, never the page
            return False
        accept = s.accept(conn)
        if accept:
            first = accept.split(',')[0].strip()
            if first.startswith(('image/', 'video/', 'audio/',
                                 'application/')):
                # an <img> or a <video> of a page: the file itself
                return False
        # 11.18: the page is for the crawlers of the messengers only;
        # a browser opening the link gets the file itself
        return s.isCrawler(conn)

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
        lines under them are "caption", "description", "info" (the
        properties of the file: {label, value}, 11.18), "text" and
        "link".

        Args:
            fields (dict): template (the file of the template), title,
                description, meta (the rows of metaRows), photo ({src,
                alt}), video ({src, poster}), caption, bodyDescription,
                info (the rows of the properties), text, link ({href,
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
        if fields.get('bodyDescription'):
            tpl.assign('description',
                       {'text': s.escape(fields['bodyDescription'])})
        for row in (fields.get('info') or []):
            tpl.assign('info', {'label': s.escape(row.get('label')),
                                'value': s.escape(row.get('value'))})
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

    @staticmethod
    def dateText(iso):
        """The shooting date of a media file as people read it (11.18).

        The metadata stores the date as ISO ("2017-10-23T20:16:54");
        the page shows "23.10.2017 20:16:54".

        Args:
            iso (str): the ISO date of the exif or of the video block.
        Returns:
            str: the date for the page, "" when there is no date.
        """
        text = str(iso or '').strip()
        m = re.match(r'^(\d{4})-(\d{2})-(\d{2})'
                     r'(?:[T ](\d{2}):(\d{2})(?::(\d{2}))?)?', text)
        if not m:
            return ''
        year, month, day, hour, minute, second = m.groups()
        out = "%s.%s.%s" % (day, month, year)
        if hour:
            out += " %s:%s" % (hour, minute)
            if second:
                out += ":%s" % second
        return out

    @staticmethod
    def durationText(seconds):
        """The duration of a video as people read it (11.18, 12.8).

        The same form as fmtDuration in www/js/PhotoViewer_Video.js.

        Args:
            seconds (int or float): the duration of the video.
        Returns:
            str: "1:23" or "1:02:03", "" when the duration is unknown.
        """
        try:
            total = int(round(float(seconds or 0)))
        except (TypeError, ValueError):
            return ''
        if total <= 0:
            return ''
        hours = total // 3600
        minutes = (total % 3600) // 60
        sec = total % 60
        if hours:
            return "%d:%02d:%02d" % (hours, minutes, sec)
        return "%d:%02d" % (minutes, sec)

    @staticmethod
    def codecLabel(codec):
        """The codec of a video as people read it (11.18).

        Args:
            codec (str): the codec name of the video block ("h264").
        Returns:
            str: "H.264", "MJPEG"; an unknown codec as it is stored.
        """
        text = str(codec or '').strip()
        if not text:
            return ''
        return PreviewPage.CODEC_LABELS.get(text.lower(), text)

    @staticmethod
    def cameraLabel(make, model):
        """The camera of a photo or of a video as one name (11.18, 11.2).

        The same rule as cameraLabel in www/js/Caption.js: the first
        word of the make without the vendor noise ("OLYMPUS IMAGING
        CORP." -> "Olympus") and the model; the make is not doubled
        when the model starts with it.

        Args:
            make (str): the make of the exif block ("OLYMPUS IMAGING
                CORP.").
            model (str): the model of the exif block ("XZ-1").
        Returns:
            str: "Olympus XZ-1", "" when both are empty.
        """
        makeText = str(make or '').strip()
        brand = ''
        if makeText:
            brand = makeText.split()[0]
            if len(brand) > 3 and brand == brand.upper():
                brand = brand[0] + brand[1:].lower()
        name = str(model or '').strip()
        if not name:
            return brand
        if not brand:
            return name
        if name.lower().startswith(brand.lower()):
            return name
        return "%s %s" % (brand, name)

    def blobAlbums(s, hash):
        """The names of the albums that hold a blob (11.18).

        Args:
            hash (str): the sha256 hash of the blob.
        Returns:
            list: the titles of the albums the file is in (without
                repeats, in the order of the album paths).
        """
        try:
            rows = s.albums.photoFolders(hash)
        except Exception:
            return []
        names = []
        for row in rows:
            title = str(row.get('name') or '').strip()
            if title and title not in names:
                names.append(title)
        return names

    def fileInfoRows(s, meta, kind, hash):
        """The properties of a media file for the page (11.18).

        The owner's requirement: for a photo the album, the exif date,
        the camera, the resolution and the size; for a video the album,
        the date of its metadata, the resolution, the duration, the
        codec and the size. Rows without a value are left out.

        Args:
            meta (dict): the metadata of the blob.
            kind (str): "photo" or "video".
            hash (str): the sha256 hash of the blob.
        Returns:
            list: the rows: {label, value} in the order they go to the
                page.
        """
        rows = []
        albums = s.blobAlbums(hash)
        if albums:
            rows.append({'label': 'Альбом' if len(albums) == 1
                                  else 'Альбомы',
                         'value': ', '.join(albums)})
        info = meta.get('video') if kind == 'video' else meta.get('exif')
        if not isinstance(info, dict):
            info = {}
        date = PreviewPage.dateText(
            info.get('dateRecorded') if kind == 'video'
            else info.get('dateTaken'))
        if date:
            rows.append({'label': 'Дата съёмки', 'value': date})
        camera = PreviewPage.cameraLabel(info.get('cameraMake'),
                                         info.get('cameraModel'))
        if camera:
            rows.append({'label': 'Камера', 'value': camera})
        width = meta.get('width')
        height = meta.get('height')
        if width and height:
            rows.append({'label': 'Разрешение',
                         'value': '%s×%s' % (width, height)})
        if kind == 'video':
            duration = PreviewPage.durationText(meta.get('duration'))
            if duration:
                rows.append({'label': 'Длительность', 'value': duration})
            codec = PreviewPage.codecLabel(meta.get('codec'))
            if codec:
                rows.append({'label': 'Кодек', 'value': codec})
        size = meta.get('size')
        if size:
            rows.append({'label': 'Размер', 'value': humanSize(size)})
        tags = [str(tag).strip() for tag in (meta.get('tags') or [])
                if str(tag).strip()]
        if tags:
            rows.append({'label': 'Теги',
                         'value': ' '.join('#%s' % tag for tag in tags)})
        return rows

    def previewSize(s, width, height):
        """The size of the preview image of a photo (21.2, 11.18).

        The preview of the viewer is made with previewSize as the limit
        of the longer side and the same proportions (the server keeps
        them); the og:image of a link preview is that image, so the
        sizes of the tag are the sizes of the file the messenger will
        download.

        Args:
            width (int): the width of the original photo.
            height (int): the height of the original photo.
        Returns:
            tuple: (width, height) of the preview, (0, 0) when the
                original size is unknown.
        """
        try:
            w = int(width or 0)
            h = int(height or 0)
        except (TypeError, ValueError):
            return (0, 0)
        if not w or not h:
            return (0, 0)
        limit = confInt(s.conf.photoalbum, 'previewSize', 1280) or 1280
        scale = min(1.0, float(limit) / float(max(w, h)))
        if scale >= 1.0:
            return (w, h)
        return (int(round(w * scale)), int(round(h * scale)))

    def blobPage(s, hash, blobName, conn):
        """The preview page of a blob (/photos/<hash>.<ext>) (12.11).

        A photo becomes a photo preview in a messenger, a video becomes a
        playable video preview (og:video with the mp4 and its poster). A
        file a browser cannot play gets the poster and the name only.

        The image of a photo in the preview (og:image, 11.18) is the
        1280 px preview, not the original file: Telegram does not take
        pictures larger than about 5 MB for a link preview, and the
        originals of a camera are 3-10 MB - the photo preview simply did
        not appear. The preview is a few hundred kilobytes; the address
        /photos/<hash>.<ext>?size=preview answers without a session.
        The poster of a video (a few tens of kilobytes) stays as it was.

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
        # 11.18: the small image of the photo for the link preview
        previewUrl = "%s/photos/%s?size=preview" % (origin, blobName)
        pageUrl = "%s/photos/%s" % (origin, blobName)
        title = s.fileTitle(meta, blobName)
        description = s.fileDescription(meta, kind)
        width = meta.get('width')
        height = meta.get('height')
        mime = str(meta.get('mime') or s.blobs.mimeByExt(ext) or '')
        fields = {'title': title, 'description': description,
                  'url': pageUrl, 'type': 'website',
                  'site': PreviewPage.SITE_NAME,
                  'caption': title,
                  'bodyDescription': str(meta.get('description') or
                                         '').strip(),
                  'info': s.fileInfoRows(meta, kind, hash)}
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
            fields['image'] = previewUrl
            pWidth, pHeight = s.previewSize(width, height)
            if pWidth and pHeight:
                fields['imageWidth'] = pWidth
                fields['imageHeight'] = pHeight
            fields['photo'] = {'src': previewUrl, 'alt': title}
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
