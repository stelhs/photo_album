from Exceptions import *
from common import *


class AlbumsVideoConvertRules():
    """Which video files need conversion (todo6 3.x, 12.10).

    A pure value object: it reads the metadata of a video blob (the
    container, the codec and the codec of the audio track) and tells
    whether a browser plays that file as it is (skip), whether it only
    has to be remuxed (H.264 inside AVI/MKV: the video stream is copied
    and the container becomes MP4 - no losses and almost no CPU) or
    whether it has to be re-encoded into H.264/MP4 (convert). It has no
    state and touches neither the disk nor the network, so every rule
    of the task is checked by reading this class alone.
    """
    # 3.1: the containers and the video codecs a browser plays
    BROWSER_CONTAINERS = ('mp4', 'mov', 'webm', 'm4v')
    BROWSER_CODECS = ('h264', 'vp9', 'av1')
    # 3.1: the audio codecs a browser plays inside those containers
    BROWSER_AUDIO = ('aac', 'opus', 'vorbis', 'mp3')
    # 3.2: these containers are remuxed when the video is already H.264
    REMUX_CONTAINERS = ('avi', 'mkv')
    # 3.1: MKV is playable only with a modern codec inside (H.264 goes
    # through a remux, see REMUX_CONTAINERS)
    MKV_CODECS = ('vp9', 'av1')
    # 9.7: MP4 is never touched, whatever is inside
    KEEP_CONTAINERS = ('mp4',)
    # the answers of decide()
    SKIP = 'skip'
    REMUX = 'remux'
    CONVERT = 'convert'

    def __init__(s):
        """Creates the rules object.

        Returns:
            AlbumsVideoConvertRules: the value object of the rules.
        """
        s._name = 'videoConvertRules'

    def name(s):
        return s._name

    def videoBlock(s, meta):
        """The video block of the metadata of a blob.

        Args:
            meta (dict): the metadata of a video blob (the "video" block
                is written by Albums.Blobs.VideoMeta).
        Returns:
            dict: the video block, an empty dict when the blob has none.
        """
        video = (meta or {}).get('video')
        if isinstance(video, dict):
            return video
        return {}

    def container(s, meta, ext=''):
        """The container of a video blob ("avi", "mp4", "mkv").

        Args:
            meta (dict): the metadata of the video blob.
            ext (str): the extension of the blob file ("mp4"), the
                fallback for a blob without the video block.
        Returns:
            str: the container in lower case, "" when it is unknown.
        """
        video = s.videoBlock(meta)
        if video.get('container'):
            return str(video['container']).lower()
        if (meta or {}).get('unknownContainer'):
            return ''
        return str(ext or '').lower()

    def videoCodec(s, meta):
        """The codec of the video stream ("h264", "mjpeg", "mpeg4").

        Args:
            meta (dict): the metadata of the video blob.
        Returns:
            str: the codec in lower case, "" when the metadata has none.
        """
        codec = (meta or {}).get('codec') or s.videoBlock(meta).get('codec')
        if not codec:
            return ''
        return str(codec).lower()

    def audioCodec(s, meta):
        """The codec of the audio track of a video blob.

        Args:
            meta (dict): the metadata of the video blob.
        Returns:
            str: the audio codec in lower case, "" when there is no
                audio or the metadata does not name it.
        """
        video = s.videoBlock(meta)
        audio = video.get('audio')
        if not isinstance(audio, dict):
            return ''
        codec = audio.get('codec')
        if not codec:
            return ''
        return str(codec).lower()

    def audioCopied(s, meta):
        """Whether the audio track may be copied as it is (2.4).

        The audio is copied when the file has no audio at all or when
        it is a single AAC track in a container the MP4 muxer takes
        over; everything else is encoded to AAC (an unknown audio codec
        is encoded too: no sound in the result is worse than a bit of
        CPU).

        Args:
            meta (dict): the metadata of the video blob.
        Returns:
            bool: True when the audio stream is copied, not encoded.
        """
        video = s.videoBlock(meta)
        if not video.get('hasAudio'):
            return True
        return s.audioCodec(meta) == 'aac'

    def decide(s, meta, ext=''):
        """What has to be done with one video blob (3.1, 3.2, 9.7).

        Args:
            meta (dict): the metadata of the video blob.
            ext (str): the extension of the blob file ("mp4").
        Returns:
            str: "skip" (a browser plays it as it is), "remux" (only
                the container changes) or "convert" (re-encode).
        """
        container = s.container(meta, ext)
        codec = s.videoCodec(meta)
        if container in AlbumsVideoConvertRules.KEEP_CONTAINERS:
            # 9.7: MP4 is never touched (even when it is big or not H.264)
            return AlbumsVideoConvertRules.SKIP
        if not container or container == 'unknown':
            # 3.1: the metadata did not parse the container. The codec
            # still tells whether a browser can play the file at all: a
            # codec no browser plays (an old AVI uploaded before the
            # parser knew it) is converted; otherwise the file is left
            # alone, because nothing is known about its container
            if codec and codec not in AlbumsVideoConvertRules.BROWSER_CODECS:
                return AlbumsVideoConvertRules.CONVERT
            return AlbumsVideoConvertRules.SKIP
        if (container in AlbumsVideoConvertRules.REMUX_CONTAINERS and
                codec == 'h264' and s.audioCopied(meta)):
            # 3.2: H.264 in AVI/MKV is a remux: fast and lossless
            return AlbumsVideoConvertRules.REMUX
        audioOk = (not s.audioCodec(meta) or
                   s.audioCodec(meta) in AlbumsVideoConvertRules.BROWSER_AUDIO)
        if (container in AlbumsVideoConvertRules.BROWSER_CONTAINERS and
                codec in AlbumsVideoConvertRules.BROWSER_CODECS and audioOk):
            return AlbumsVideoConvertRules.SKIP
        if (container == 'mkv' and
                codec in AlbumsVideoConvertRules.MKV_CODECS and audioOk):
            # 3.1: MKV with VP9/AV1 inside is played as it is
            return AlbumsVideoConvertRules.SKIP
        return AlbumsVideoConvertRules.CONVERT

    def reason(s, meta, ext='', mode=None):
        """Why a file is skipped, remuxed or converted (the log text).

        Args:
            meta (dict): the metadata of the video blob.
            ext (str): the extension of the blob file ("mp4").
            mode (str or None): the answer of decide(); it is counted
                again when None.
        Returns:
            str: the Russian line for the log of the task (the task
                texts are Russian, 12.x).
        """
        if mode is None:
            mode = s.decide(meta, ext)
        container = s.container(meta, ext)
        codec = s.videoCodec(meta)
        audio = s.audioCodec(meta)
        name = '%s/%s' % (container or '?', codec or '?')
        if mode == AlbumsVideoConvertRules.SKIP:
            if container in AlbumsVideoConvertRules.KEEP_CONTAINERS:
                return 'пропущен: MP4 не конвертируется'
            if container in ('mov', 'webm', 'm4v', 'mkv'):
                return 'пропущен: браузер играет (%s)' % name
            return 'пропущен: формат не распознан'
        if mode == AlbumsVideoConvertRules.REMUX:
            return 'ремукс без потерь: %s -> mp4/h264' % name
        if not container:
            return 'конвертация: %s, контейнер не распознан -> mp4/h264' % (
                codec or '?')
        if audio and audio not in AlbumsVideoConvertRules.BROWSER_AUDIO:
            return 'конвертация: %s, звук %s -> mp4/h264 + aac' % (name,
                                                                   audio)
        return 'конвертация: %s -> mp4/h264' % name

    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
