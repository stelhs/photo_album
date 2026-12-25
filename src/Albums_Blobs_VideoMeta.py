import os
import re
import time
import math
import calendar
from Exceptions import *
from common import *


class AlbumsBlobsVideoMeta():
    # 5.11: metadata of a video file without external
    # dependencies: MP4/MOV/3GP boxes, MKV/WebM (EBML) and AVI (RIFF).
    # ffprobe, when installed, gives the same fields and overrides the
    # parsed values. Only the needed boxes/elements are read: a video of
    # several gigabytes is never read as a whole.
    """The video metadata parser.

    Reads the container of a video file (MP4/MOV/3GP boxes, MKV/WebM
    EBML, AVI RIFF): sizes, duration, frame rate, codecs, audio and the
    tags; ffprobe is used as an optional refinement when it is
    installed. The result is the video block stored in the metadata of
    the blob. Has no domain state: pure reading of a file or a buffer.
    """
    MAX_BOX = 4194304
    MAX_MKV_HEAD = 8388608
    MAX_AVI_HEAD = 1048576
    MAX_STTS_ENTRIES = 500000
    MAC_EPOCH = 2082844800
    MKV_EPOCH = 978307200
    ISO_RE = re.compile(r'^(\d{4})-(\d{2})-(\d{2})[T ]'
                        r'(\d{2}):(\d{2}):(\d{2})(?:\.\d+)?'
                        r'(Z|[+-]\d{2}:?\d{2})?$')
    ISO6709_RE = re.compile(r'([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)'
                            r'(?:([+-]\d+(?:\.\d+)?))?')
    FIELDS = ('container', 'duration', 'size', 'bitrate', 'width',
              'height', 'fps', 'rotation', 'codec', 'codecTag',
              'profile', 'pixFmt', 'hasAudio', 'audio', 'dateRecordedRaw',
              'dateRecorded', 'tzOffset', 'cameraMake', 'cameraModel',
              'software', 'title', 'comment', 'artist', 'encoder', 'gps')
    AVC_PROFILES = {66: 'Baseline', 77: 'Main', 88: 'Extended',
                    100: 'High', 110: 'High 10', 122: 'High 4:2:2',
                    244: 'High 4:4:4'}
    HEVC_PROFILES = {1: 'Main', 2: 'Main 10', 3: 'Main Still Picture',
                     4: 'Range Extensions'}
    VIDEO_CODECS = {'avc1': 'h264', 'avc3': 'h264', 'hvc1': 'hevc',
                    'hev1': 'hevc', 'mp4v': 'mpeg4', 'vp08': 'vp8',
                    'vp09': 'vp9', 'av01': 'av1', 'mjpa': 'mjpeg',
                    'jpeg': 'mjpeg'}
    AUDIO_CODECS = {'mp4a': 'aac', 'ac-3': 'ac3', 'ec-3': 'eac3',
                    'mp3 ': 'mp3', 'opus': 'opus', 'Opus': 'opus',
                    'alac': 'alac', 'sowt': 'pcm', 'twos': 'pcm'}
    MKV_CODECS = {'V_MPEG4/ISO/AVC': 'h264', 'V_MPEG4/ISO/ASP': 'mpeg4',
                  'V_MPEG4/ISO/SP': 'mpeg4', 'V_MPEGH/ISO/HEVC': 'hevc',
                  'V_VP8': 'vp8', 'V_VP9': 'vp9', 'V_AV1': 'av1',
                  'V_MJPEG': 'mjpeg', 'A_AAC': 'aac', 'A_AAC/MPEG4/LC': 'aac',
                  'A_OPUS': 'opus', 'A_VORBIS': 'vorbis',
                  'A_MPEG/L3': 'mp3', 'A_AC3': 'ac3', 'A_EAC3': 'eac3'}
    AVI_CODECS = {'H264': 'h264', 'X264': 'h264', 'h264': 'h264',
                  'HEVC': 'hevc', 'H265': 'hevc', 'XVID': 'mpeg4',
                  'DIVX': 'mpeg4', 'FMP4': 'mpeg4', 'MJPG': 'mjpeg',
                  'VP80': 'vp8', 'VP90': 'vp9', 'AV01': 'av1'}
    TAG_NAMES = {'\xa9nam': 'title', '\xa9ART': 'artist',
                 '\xa9day': 'date', '\xa9too': 'encoder',
                 '\xa9cmt': 'comment', '\xa9xyz': 'location',
                 '\xa9mak': 'make', '\xa9mod': 'model',
                 '\xa9swr': 'software'}

    def __init__(s, blobs):
        """Creates the object.

        Args:
            blobs (AlbumsBlobs): the registry of the media blobs
        """
        s._name = 'videoMeta'
        s.blobs = blobs
        s.log = blobs.log

    def name(s):
        return s._name


    def fromFile(s, path, probe=None):
        """Returns the from file.

        Args:
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
            probe (dict): the parsers answer about the video (ffprobe JSON)
        Returns:
            str: the from file
        """
        # probe - the parsed ffprobe JSON of the file or None
        result = {}
        try:
            result = s.readContainer(path)
        except Exception as e:
            s.log.info("can't read video metadata %s: %s" % (path, e))
            result = {}
        if isinstance(probe, dict):
            result = s.merge(result, s.fromProbe(probe))
        if os.path.isfile(path):
            result['size'] = os.path.getsize(path)
        return s.ordered(result)


    def ordered(s, result):
        """Returns the ordered.

        Args:
            result (dict): the dictionary with the fields of the result
        Returns:
            list: the ordered
        """
        # the fields of 5.1 in the documented order
        rows = {}
        for key in AlbumsBlobsVideoMeta.FIELDS:
            if key in result and result[key] not in (None, '', {}):
                rows[key] = result[key]
        for key in sorted(result):
            if key not in rows and result[key] not in (None, '', {}):
                rows[key] = result[key]
        return rows


    def merge(s, base, extra):
        """Merges the object.

        Args:
            base (str): the start of the text
            extra (dict): the extra fields of the audit entry
        Returns:
            dict: the merge
        """
        result = dict(base)
        for key, value in (extra or {}).items():
            if value is None or value == '' or value == {}:
                continue
            if isinstance(value, dict) and isinstance(result.get(key), dict):
                merged = dict(result[key])
                for subKey, subValue in value.items():
                    if subValue in (None, '', {}):
                        continue
                    merged[subKey] = subValue
                result[key] = merged
            else:
                result[key] = value
        return result


    # ----- containers -----

    def readContainer(s, path):
        """Reads the container.

        Args:
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
        Returns:
            dict: the read container
        """
        with open(path, 'rb') as f:
            head = f.read(16)
        if len(head) < 12:
            return {}
        if head[:4] == b'\x1a\x45\xdf\xa3':
            return s.readMkv(path)
        if head[:4] == b'RIFF' and head[8:12] == b'AVI ':
            return s.readAvi(path)
        kind = head[4:8]
        if kind in (b'ftyp', b'moov', b'mdat', b'wide', b'free',
                    b'skip', b'pnot'):
            return s.readMp4(path)
        return {}


    def payload(s, f, start, end, limit=None):
        """Returns the payload.

        Args:
            f (file object): the opened file to read from or to write to
            start (int): the offset of the box in the file in bytes
            end (int): the offset of the end of the box in bytes
            limit (int): how many rows to return at most
        Returns:
            bytes: the payload
        """
        size = end - start
        if size <= 0:
            return b''
        if limit is not None and size > limit:
            size = limit
        f.seek(start)
        return f.read(size)


    def boxes(s, f, start, end):
        """Returns the boxes.

        Args:
            f (file object): the opened file to read from or to write to
            start (int): the offset of the box in the file in bytes
            end (int): the offset of the end of the box in bytes
        """
        # MP4/MOV box headers: size(4) type(4) [size64 if size == 1]
        pos = start
        count = 0
        while pos + 8 <= end and count < 100000:
            count += 1
            f.seek(pos)
            head = f.read(8)
            if len(head) < 8:
                break
            size = int.from_bytes(head[0:4], 'big')
            kind = head[4:8].decode('latin-1')
            header = 8
            if size == 1:
                big = f.read(8)
                if len(big) < 8:
                    break
                size = int.from_bytes(big, 'big')
                header = 16
            elif size == 0:
                size = end - pos
            if size < header:
                break
            yield kind, pos + header, min(pos + size, end)
            pos += size


    def readMp4(s, path):
        """Reads the mp4.

        Args:
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
        Returns:
            dict: the read mp4
        """
        info = {}
        with open(path, 'rb') as f:
            f.seek(0, os.SEEK_END)
            total = f.tell()
            for kind, start, end in s.boxes(f, 0, total):
                if kind == 'ftyp':
                    brand = s.payload(f, start, end, 16)
                    info['brand'] = brand[:4].decode('latin-1', 'ignore')
                elif kind == 'moov':
                    s.readMoov(f, start, end, info)
        return s.buildMp4(info)


    def readMoov(s, f, start, end, info):
        """Reads the moov.

        Args:
            f (file object): the opened file to read from or to write to
            start (int): the offset of the box in the file in bytes
            end (int): the offset of the end of the box in bytes
            info (dict): the dictionary with the details of the object
        """
        if end - start > AlbumsBlobsVideoMeta.MAX_BOX * 8:
            end = start + AlbumsBlobsVideoMeta.MAX_BOX * 8
        for kind, cstart, cend in s.boxes(f, start, end):
            if kind == 'mvhd':
                s.readMvhd(f, cstart, cend, info)
            elif kind == 'trak':
                s.readTrak(f, cstart, cend, info)
            elif kind == 'udta':
                s.readUdta(f, cstart, cend, info)
            elif kind == 'meta':
                s.readMeta(f, cstart + 4, cend, info)


    def readMvhd(s, f, start, end, info):
        """Reads the mvhd.

        Args:
            f (file object): the opened file to read from or to write to
            start (int): the offset of the box in the file in bytes
            end (int): the offset of the end of the box in bytes
            info (dict): the dictionary with the details of the object
        """
        data = s.payload(f, start, end, 128)
        if len(data) < 20:
            return
        if data[0] == 1:
            if len(data) < 32:
                return
            creation = int.from_bytes(data[4:12], 'big')
            timescale = int.from_bytes(data[20:24], 'big')
            duration = int.from_bytes(data[24:32], 'big')
        else:
            creation = int.from_bytes(data[4:8], 'big')
            timescale = int.from_bytes(data[12:16], 'big')
            duration = int.from_bytes(data[16:20], 'big')
        if timescale and duration:
            info['duration'] = round(duration / float(timescale), 3)
        if creation > 0:
            info['creation'] = creation - AlbumsBlobsVideoMeta.MAC_EPOCH


    def readTrak(s, f, start, end, info):
        """Reads the trak.

        Args:
            f (file object): the opened file to read from or to write to
            start (int): the offset of the box in the file in bytes
            end (int): the offset of the end of the box in bytes
            info (dict): the dictionary with the details of the object
        """
        track = {'hint': None}
        for kind, cstart, cend in s.boxes(f, start, end):
            if kind == 'tkhd':
                s.readTkhd(f, cstart, cend, track)
            elif kind == 'mdia':
                s.readMdia(f, cstart, cend, track)
        hint = track.get('hint')
        if hint == 'vide':
            for key in ('width', 'height', 'rotation', 'codec', 'codecTag',
                        'profile'):
                if track.get(key) is not None:
                    info[key] = track[key]
            if track.get('samples'):
                info['samples'] = track['samples']
            scale = track.get('timescale') or 0
            if scale and track.get('mdDuration'):
                info['trackDuration'] = round(
                    track['mdDuration'] / float(scale), 3)
        elif hint == 'soun':
            info['hasAudio'] = True
            audio = {}
            for key in ('codec', 'channels', 'sampleRate'):
                if track.get(key) is not None:
                    audio[key] = track[key]
            if audio:
                info['audio'] = audio


    def readTkhd(s, f, start, end, track):
        """Reads the tkhd.

        Args:
            f (file object): the opened file to read from or to write to
            start (int): the offset of the box in the file in bytes
            end (int): the offset of the end of the box in bytes
            track (dict): the description of one media track of the video
        """
        data = s.payload(f, start, end, 256)
        if len(data) < 84:
            return
        width = int.from_bytes(data[-8:-4], 'big') / 65536.0
        height = int.from_bytes(data[-4:], 'big') / 65536.0
        if width:
            track['width'] = int(round(width))
        if height:
            track['height'] = int(round(height))
        matrix = data[-44:-8]
        if len(matrix) == 36:
            a = s.fixed(matrix[0:4])
            b = s.fixed(matrix[4:8])
            track['rotation'] = s.rotationOf(a, b)


    @staticmethod
    def fixed(raw):
        """Returns the fixed.

        Args:
            raw (bytes or str): the raw text or bytes to work with
        Returns:
            float: the fixed
        """
        value = int.from_bytes(raw, 'big', signed=True)
        return value / 65536.0


    @staticmethod
    def rotationOf(a, b):
        """Returns the rotation of.

        Args:
            a (float): the first number of the rotation pair
            b (float): the second number of the rotation pair
        Returns:
            int: the rotation of
        """
        if abs(a) < 1e-6 and abs(b) < 1e-6:
            return 0
        deg = round(math.degrees(math.atan2(b, a)))
        return (deg + 360) % 360


    def readMdia(s, f, start, end, track):
        """Reads the mdia.

        Args:
            f (file object): the opened file to read from or to write to
            start (int): the offset of the box in the file in bytes
            end (int): the offset of the end of the box in bytes
            track (dict): the description of one media track of the video
        """
        for kind, cstart, cend in s.boxes(f, start, end):
            if kind == 'hdlr':
                data = s.payload(f, cstart, cend, 32)
                if len(data) >= 12:
                    track['hint'] = data[8:12].decode('latin-1', 'ignore')
            elif kind == 'mdhd':
                data = s.payload(f, cstart, cend, 64)
                if len(data) >= 20:
                    if data[0] == 1 and len(data) >= 32:
                        scale = int.from_bytes(data[20:24], 'big')
                        duration = int.from_bytes(data[24:32], 'big')
                    else:
                        scale = int.from_bytes(data[12:16], 'big')
                        duration = int.from_bytes(data[16:20], 'big')
                    track['timescale'] = scale
                    track['mdDuration'] = duration
            elif kind == 'minf':
                s.readMinf(f, cstart, cend, track)


    def readMinf(s, f, start, end, track):
        """Reads the minf.

        Args:
            f (file object): the opened file to read from or to write to
            start (int): the offset of the box in the file in bytes
            end (int): the offset of the end of the box in bytes
            track (dict): the description of one media track of the video
        """
        for kind, cstart, cend in s.boxes(f, start, end):
            if kind != 'stbl':
                continue
            for sub, astart, aend in s.boxes(f, cstart, cend):
                if sub == 'stsd':
                    s.readStsd(f, astart, aend, track)
                elif sub == 'stts':
                    s.readStts(f, astart, aend, track)


    def readStsd(s, f, start, end, track):
        """Reads the stsd.

        Args:
            f (file object): the opened file to read from or to write to
            start (int): the offset of the box in the file in bytes
            end (int): the offset of the end of the box in bytes
            track (dict): the description of one media track of the video
        """
        for kind, cstart, cend in s.boxes(f, start + 8, end):
            track['codecTag'] = kind
            hint = track.get('hint')
            if hint == 'vide':
                track['codec'] = AlbumsBlobsVideoMeta.VIDEO_CODECS.get(kind)
                if kind in ('avc1', 'avc3'):
                    profile = s.readAvcC(f, cstart, cend)
                    if profile:
                        track['profile'] = profile
                elif kind in ('hvc1', 'hev1'):
                    profile = s.readHvcC(f, cstart, cend)
                    if profile:
                        track['profile'] = profile
            elif hint == 'soun':
                track['codec'] = AlbumsBlobsVideoMeta.AUDIO_CODECS.get(
                    kind)
                data = s.payload(f, cstart, cend, 28)
                if len(data) >= 28:
                    channels = int.from_bytes(data[16:18], 'big')
                    if channels:
                        track['channels'] = channels
                    rate = int.from_bytes(data[24:28], 'big') / 65536.0
                    if rate:
                        track['sampleRate'] = int(round(rate))
            break


    def readAvcC(s, f, start, end):
        """Reads the avc c.

        Args:
            f (file object): the opened file to read from or to write to
            start (int): the offset of the box in the file in bytes
            end (int): the offset of the end of the box in bytes
        Returns:
            str or None: the read avc c
        """
        # VisualSampleEntry: 78 bytes, then the child boxes
        for kind, cstart, cend in s.boxes(f, start + 78, end):
            if kind != 'avcC':
                continue
            data = s.payload(f, cstart, cend, 8)
            if len(data) >= 2:
                return AlbumsBlobsVideoMeta.AVC_PROFILES.get(data[1])
        return None


    def readHvcC(s, f, start, end):
        """Reads the hvc c.

        Args:
            f (file object): the opened file to read from or to write to
            start (int): the offset of the box in the file in bytes
            end (int): the offset of the end of the box in bytes
        Returns:
            str or None: the read hvc c
        """
        for kind, cstart, cend in s.boxes(f, start + 78, end):
            if kind != 'hvcC':
                continue
            data = s.payload(f, cstart, cend, 4)
            if len(data) >= 2:
                return AlbumsBlobsVideoMeta.HEVC_PROFILES.get(
                    data[1] & 0x1f)
        return None


    def readStts(s, f, start, end, track):
        """Reads the stts.

        Args:
            f (file object): the opened file to read from or to write to
            start (int): the offset of the box in the file in bytes
            end (int): the offset of the end of the box in bytes
            track (dict): the description of one media track of the video
        """
        # the table of sample times: one entry per group of frames, the
        # frame count of the track is the sum of the sample counts. The
        # table is read in chunks: a long video may have tens of
        # thousands of entries.
        f.seek(start)
        head = f.read(8)
        if len(head) < 8:
            return
        count = int.from_bytes(head[4:8], 'big')
        if count > AlbumsBlobsVideoMeta.MAX_STTS_ENTRIES:
            return
        samples = 0
        left = count
        while left > 0:
            chunk = f.read(min(left, 8192) * 8)
            if not chunk:
                break
            rows = len(chunk) // 8
            for i in range(rows):
                samples += int.from_bytes(chunk[i * 8:i * 8 + 4], 'big')
            left -= rows
        if samples:
            track['samples'] = samples


    def readUdta(s, f, start, end, info):
        """Reads the udta.

        Args:
            f (file object): the opened file to read from or to write to
            start (int): the offset of the box in the file in bytes
            end (int): the offset of the end of the box in bytes
            info (dict): the dictionary with the details of the object
        """
        tags = info.setdefault('tags', {})
        for kind, cstart, cend in s.boxes(f, start, end):
            if kind == 'meta':
                s.readMeta(f, cstart + 4, cend, info)
            elif kind in AlbumsBlobsVideoMeta.TAG_NAMES:
                value = s.tagValue(f, cstart, cend)
                if value:
                    tags[AlbumsBlobsVideoMeta.TAG_NAMES[kind]] = value


    def readMeta(s, f, start, end, info):
        """Reads the meta.

        Args:
            f (file object): the opened file to read from or to write to
            start (int): the offset of the box in the file in bytes
            end (int): the offset of the end of the box in bytes
            info (dict): the dictionary with the details of the object
        """
        for kind, cstart, cend in s.boxes(f, start, end):
            if kind == 'ilst':
                s.readIlst(f, cstart, cend, info)


    def readIlst(s, f, start, end, info):
        """Reads the ilst.

        Args:
            f (file object): the opened file to read from or to write to
            start (int): the offset of the box in the file in bytes
            end (int): the offset of the end of the box in bytes
            info (dict): the dictionary with the details of the object
        """
        tags = info.setdefault('tags', {})
        for kind, cstart, cend in s.boxes(f, start, end):
            if kind == '----':
                key, value = s.readFreeTag(f, cstart, cend)
                if key and value:
                    tags[key.lower()] = value
            elif kind in AlbumsBlobsVideoMeta.TAG_NAMES:
                value = s.tagValue(f, cstart, cend)
                if value:
                    tags[AlbumsBlobsVideoMeta.TAG_NAMES[kind]] = value


    def readFreeTag(s, f, start, end):
        """Reads the free tag.

        Args:
            f (file object): the opened file to read from or to write to
            start (int): the offset of the box in the file in bytes
            end (int): the offset of the end of the box in bytes
        Returns:
            tuple: the read free tag
        """
        key = None
        value = None
        for kind, cstart, cend in s.boxes(f, start, end):
            if kind == 'name':
                data = s.payload(f, cstart, cend, 256)
                key = data[4:].decode('utf-8', 'replace').strip()
            elif kind == 'data':
                data = s.payload(f, cstart, cend, 1024)
                if len(data) > 8:
                    value = data[8:].decode('utf-8', 'replace').strip(
                        '\x00 \t\r\n')
        return key, value


    def tagValue(s, f, start, end):
        """Returns the tag value.

        Args:
            f (file object): the opened file to read from or to write to
            start (int): the offset of the box in the file in bytes
            end (int): the offset of the end of the box in bytes
        Returns:
            str or None: the tag value
        """
        # a \xa9-tag holds one "data" box: type(4) locale(4) value
        for kind, cstart, cend in s.boxes(f, start, end):
            if kind != 'data':
                continue
            data = s.payload(f, cstart, cend, 1024)
            if len(data) <= 8:
                return None
            return data[8:].decode('utf-8', 'replace').strip(
                '\x00 \t\r\n')
        return None


    def buildMp4(s, info):
        """Builds the mp4.

        Args:
            info (dict): the dictionary with the details of the object
        Returns:
            dict: the build mp4
        """
        result = {'container': 'mp4'}
        brand = info.get('brand') or ''
        if brand == 'qt  ':
            result['container'] = 'mov'
        elif brand.startswith('3g'):
            result['container'] = '3gp'
        for key in ('duration', 'width', 'height', 'fps', 'codec',
                    'codecTag', 'profile', 'rotation'):
            if info.get(key) is not None:
                result[key] = info[key]
        if 'fps' not in result and info.get('samples'):
            # frames over the movie duration: more reliable than the
            # stts deltas, variable frame rate files disagree with them
            duration = info.get('duration') or info.get('trackDuration')
            if duration:
                result['fps'] = round(info['samples'] / duration, 2)
        if 'rotation' not in result and (info.get('width') or
                                         info.get('height')):
            result['rotation'] = 0
        if info.get('hasAudio'):
            result['hasAudio'] = True
            if info.get('audio'):
                result['audio'] = info['audio']
        else:
            result['hasAudio'] = False
        tags = info.get('tags') or {}
        s.applyTags(result, tags)
        if 'dateRecorded' not in result and info.get('creation'):
            s.setUnixDate(result, info['creation'])
        return result


    # ----- MKV / WebM (EBML) -----

    def readMkv(s, path):
        """Reads the mkv.

        Args:
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
        Returns:
            dict: the read mkv
        """
        with open(path, 'rb') as f:
            data = f.read(AlbumsBlobsVideoMeta.MAX_MKV_HEAD)
        info = {}
        pos = 0
        while pos < len(data):
            elem, pos = s.ebmlId(data, pos)
            if elem is None:
                break
            size, pos = s.ebmlSize(data, pos)
            if size is None:
                break
            end = min(pos + size, len(data))
            if elem == 0x18538067:
                s.readMkvSegment(data, pos, end, info)
                break
            pos = end
        return s.buildMkv(info)


    def readMkvSegment(s, data, start, end, info):
        """Reads the mkv segment.

        Args:
            data (dict): a plain dictionary of fields (the JSON of a file or of
                         a request)
            start (int): the offset of the box in the file in bytes
            end (int): the offset of the end of the box in bytes
            info (dict): the dictionary with the details of the object
        """
        pos = start
        while pos < end:
            elem, pos = s.ebmlId(data, pos)
            if elem is None:
                break
            size, pos = s.ebmlSize(data, pos)
            if size is None:
                break
            stop = min(pos + size, end)
            if elem == 0x1549a966:
                s.readMkvInfo(data, pos, stop, info)
            elif elem == 0x1654ae6b:
                s.readMkvTracks(data, pos, stop, info)
            elif elem == 0x1254c367:
                s.readMkvTags(data, pos, stop, info)
            pos = stop


    def ebmlChildren(s, data, start, end):
        """Returns the ebml children.

        Args:
            data (dict): a plain dictionary of fields (the JSON of a file or of
                         a request)
            start (int): the offset of the box in the file in bytes
            end (int): the offset of the end of the box in bytes
        """
        pos = start
        count = 0
        while pos < end and count < 1000:
            count += 1
            elem, pos = s.ebmlId(data, pos)
            if elem is None:
                break
            size, pos = s.ebmlSize(data, pos)
            if size is None:
                break
            stop = min(pos + size, end)
            yield elem, pos, stop
            pos = stop


    def ebmlId(s, data, pos):
        """Returns the ebml id.

        Args:
            data (dict): a plain dictionary of fields (the JSON of a file or of
                         a request)
            pos (int): the position in the stream or in the text
        Returns:
            int: the ebml id
        """
        if pos >= len(data):
            return None, pos
        first = data[pos]
        for length in (1, 2, 3, 4):
            if first & (0x80 >> (length - 1)):
                if pos + length > len(data):
                    return None, pos
                return int.from_bytes(data[pos:pos + length],
                                      'big'), pos + length
        return None, pos


    def ebmlSize(s, data, pos):
        """Returns the ebml size.

        Args:
            data (dict): a plain dictionary of fields (the JSON of a file or of
                         a request)
            pos (int): the position in the stream or in the text
        Returns:
            int: the ebml size
        """
        if pos >= len(data):
            return None, pos
        first = data[pos]
        length = 1
        while length <= 8 and not (first & (0x80 >> (length - 1))):
            length += 1
        if length > 8 or pos + length > len(data):
            return None, pos
        raw = data[pos:pos + length]
        value = raw[0] & (0xff >> length)
        for b in raw[1:]:
            value = (value << 8) | b
        return value, pos + length


    def ebmlUint(s, chunk):
        """Returns the ebml uint.

        Args:
            chunk (bytes): the next chunk of the body
        Returns:
            int or None: the ebml uint
        """
        if not chunk:
            return None
        return int.from_bytes(chunk, 'big')


    def ebmlFloat(s, chunk):
        """Returns the ebml float.

        Args:
            chunk (bytes): the next chunk of the body
        Returns:
            float or None: the ebml float
        """
        if len(chunk) == 4:
            import struct
            return struct.unpack('>f', chunk)[0]
        if len(chunk) == 8:
            import struct
            return struct.unpack('>d', chunk)[0]
        return None


    def ebmlText(s, chunk):
        """Returns the ebml text.

        Args:
            chunk (bytes): the next chunk of the body
        Returns:
            str: the ebml text
        """
        return chunk.decode('utf-8', 'replace').strip('\x00 \t\r\n')


    def readMkvInfo(s, data, start, end, info):
        """Reads the mkv info.

        Args:
            data (dict): a plain dictionary of fields (the JSON of a file or of
                         a request)
            start (int): the offset of the box in the file in bytes
            end (int): the offset of the end of the box in bytes
            info (dict): the dictionary with the details of the object
        """
        for elem, cstart, cend in s.ebmlChildren(data, start, end):
            chunk = data[cstart:cend]
            if elem == 0x2ad7b1:
                value = s.ebmlUint(chunk)
                if value:
                    info['timecodeScale'] = value
            elif elem == 0x4489:
                value = s.ebmlFloat(chunk)
                if value:
                    info['mkvDuration'] = value
            elif elem == 0x7ba9:
                info.setdefault('tags', {})['title'] = s.ebmlText(chunk)
            elif elem == 0x4d80:
                info.setdefault('tags', {})['muxingApp'] = s.ebmlText(chunk)
            elif elem == 0x5741:
                info.setdefault('tags', {})['writingApp'] = s.ebmlText(
                    chunk)
            elif elem == 0x4461:
                value = s.ebmlUint(chunk)
                if value:
                    info['creation'] = (AlbumsBlobsVideoMeta.MKV_EPOCH +
                                        value / 1000000000.0)


    def readMkvTracks(s, data, start, end, info):
        """Reads the mkv tracks.

        Args:
            data (dict): a plain dictionary of fields (the JSON of a file or of
                         a request)
            start (int): the offset of the box in the file in bytes
            end (int): the offset of the end of the box in bytes
            info (dict): the dictionary with the details of the object
        """
        for elem, cstart, cend in s.ebmlChildren(data, start, end):
            if elem != 0xae:
                continue
            track = {'type': None}
            for sub, astart, aend in s.ebmlChildren(data, cstart, cend):
                chunk = data[astart:aend]
                if sub == 0x83:
                    track['type'] = s.ebmlUint(chunk)
                elif sub == 0x86:
                    track['codecId'] = s.ebmlText(chunk)
                elif sub == 0x23e383:
                    value = s.ebmlUint(chunk)
                    if value:
                        track['defaultDuration'] = value
                elif sub == 0xe0:
                    s.readMkvVideo(data, astart, aend, track)
                elif sub == 0xe1:
                    s.readMkvAudio(data, astart, aend, track)
            s.applyMkvTrack(info, track)


    def readMkvVideo(s, data, start, end, track):
        """Reads the mkv video.

        Args:
            data (dict): a plain dictionary of fields (the JSON of a file or of
                         a request)
            start (int): the offset of the box in the file in bytes
            end (int): the offset of the end of the box in bytes
            track (dict): the description of one media track of the video
        """
        for elem, cstart, cend in s.ebmlChildren(data, start, end):
            chunk = data[cstart:cend]
            if elem == 0xb0:
                track['width'] = s.ebmlUint(chunk)
            elif elem == 0xba:
                track['height'] = s.ebmlUint(chunk)


    def readMkvAudio(s, data, start, end, track):
        """Reads the mkv audio.

        Args:
            data (dict): a plain dictionary of fields (the JSON of a file or of
                         a request)
            start (int): the offset of the box in the file in bytes
            end (int): the offset of the end of the box in bytes
            track (dict): the description of one media track of the video
        """
        for elem, cstart, cend in s.ebmlChildren(data, start, end):
            chunk = data[cstart:cend]
            if elem == 0xb5:
                value = s.ebmlFloat(chunk)
                if value:
                    track['sampleRate'] = int(round(value))
            elif elem == 0x9f:
                track['channels'] = s.ebmlUint(chunk)


    def applyMkvTrack(s, info, track):
        """Applies the mkv track.

        Args:
            info (dict): the dictionary with the details of the object
            track (dict): the description of one media track of the video
        """
        codecId = track.get('codecId') or ''
        codec = AlbumsBlobsVideoMeta.MKV_CODECS.get(codecId)
        if track.get('type') == 1:
            if track.get('width'):
                info['width'] = track['width']
            if track.get('height'):
                info['height'] = track['height']
            if codec:
                info['codec'] = codec
            info['codecTag'] = codecId or None
            if track.get('defaultDuration'):
                info['fps'] = round(
                    1000000000.0 / track['defaultDuration'], 2)
        elif track.get('type') == 2:
            info['hasAudio'] = True
            audio = {}
            if codec:
                audio['codec'] = codec
            if track.get('channels'):
                audio['channels'] = track['channels']
            if track.get('sampleRate'):
                audio['sampleRate'] = track['sampleRate']
            if audio:
                info['audio'] = audio


    def readMkvTags(s, data, start, end, info):
        """Reads the mkv tags.

        Args:
            data (dict): a plain dictionary of fields (the JSON of a file or of
                         a request)
            start (int): the offset of the box in the file in bytes
            end (int): the offset of the end of the box in bytes
            info (dict): the dictionary with the details of the object
        """
        tags = info.setdefault('tags', {})
        for elem, cstart, cend in s.ebmlChildren(data, start, end):
            if elem != 0x7373:
                continue
            for sub, astart, aend in s.ebmlChildren(data, cstart, cend):
                if sub != 0x67c8:
                    continue
                name = None
                value = None
                for field, bstart, bend in s.ebmlChildren(data, astart,
                                                          aend):
                    chunk = data[bstart:bend]
                    if field == 0x45a3:
                        name = s.ebmlText(chunk)
                    elif field == 0x4487:
                        value = s.ebmlText(chunk)
                if name and value:
                    tags[name.lower()] = value


    def buildMkv(s, info):
        """Builds the mkv.

        Args:
            info (dict): the dictionary with the details of the object
        Returns:
            dict: the build mkv
        """
        result = {'container': 'mkv'}
        scale = info.get('timecodeScale') or 1000000
        if info.get('mkvDuration'):
            result['duration'] = round(
                info['mkvDuration'] * scale / 1000000000.0, 3)
        for key in ('width', 'height', 'fps', 'codec', 'codecTag'):
            if info.get(key) is not None:
                result[key] = info[key]
        if info.get('hasAudio'):
            result['hasAudio'] = True
            if info.get('audio'):
                result['audio'] = info['audio']
        else:
            result['hasAudio'] = False
        tags = info.get('tags') or {}
        if tags.get('writingApp'):
            tags.setdefault('encoder', tags['writingApp'])
        s.applyTags(result, tags)
        if 'dateRecorded' not in result and info.get('creation'):
            s.setUnixDate(result, info['creation'])
        return result


    # ----- AVI (RIFF) -----

    def readAvi(s, path):
        """Reads the avi.

        Args:
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
        Returns:
            dict: the read avi
        """
        with open(path, 'rb') as f:
            data = f.read(AlbumsBlobsVideoMeta.MAX_AVI_HEAD)
        info = {}
        s.readRiff(data, 12, len(data), info)
        return s.buildAvi(info)


    def readRiff(s, data, start, end, info):
        """Reads the riff.

        Args:
            data (dict): a plain dictionary of fields (the JSON of a file or of
                         a request)
            start (int): the offset of the box in the file in bytes
            end (int): the offset of the end of the box in bytes
            info (dict): the dictionary with the details of the object
        """
        pos = start
        while pos + 8 <= end:
            kind = data[pos:pos + 4]
            size = int.from_bytes(data[pos + 4:pos + 8], 'little')
            body = pos + 8
            stop = min(body + size, end)
            if kind == b'LIST':
                listKind = data[body:body + 4]
                s.readRiff(data, body + 4, stop, info)
            elif kind == b'avih':
                s.readAvih(data, body, stop, info)
            elif kind == b'strh':
                s.readStrh(data, body, stop, info)
            elif kind == b'strf':
                s.readStrf(data, body, stop, info)
            pos = stop + (size & 1)


    def readAvih(s, data, start, end, info):
        """Reads the avih.

        Args:
            data (dict): a plain dictionary of fields (the JSON of a file or of
                         a request)
            start (int): the offset of the box in the file in bytes
            end (int): the offset of the end of the box in bytes
            info (dict): the dictionary with the details of the object
        """
        chunk = data[start:start + 40]
        if len(chunk) < 40:
            return
        micro = int.from_bytes(chunk[0:4], 'little')
        frames = int.from_bytes(chunk[16:20], 'little')
        info['width'] = int.from_bytes(chunk[32:36], 'little')
        info['height'] = int.from_bytes(chunk[36:40], 'little')
        if micro:
            info['fps'] = round(1000000.0 / micro, 2)
        if micro and frames:
            info['duration'] = round(micro * frames / 1000000.0, 3)
        elif micro:
            info['microPerFrame'] = micro


    def readStrh(s, data, start, end, info):
        """Reads the strh.

        Args:
            data (dict): a plain dictionary of fields (the JSON of a file or of
                         a request)
            start (int): the offset of the box in the file in bytes
            end (int): the offset of the end of the box in bytes
            info (dict): the dictionary with the details of the object
        """
        chunk = data[start:start + 40]
        if len(chunk) < 36:
            return
        streamType = chunk[0:4].decode('latin-1', 'ignore')
        info['streamType'] = streamType
        handler = chunk[4:8].decode('latin-1', 'ignore')
        if streamType == 'vids' and handler in AlbumsBlobsVideoMeta.AVI_CODECS:
            info['codec'] = AlbumsBlobsVideoMeta.AVI_CODECS[handler]
            info['codecTag'] = handler
        info['streamScale'] = int.from_bytes(chunk[20:24], 'little')
        info['streamRate'] = int.from_bytes(chunk[24:28], 'little')
        info['streamLength'] = int.from_bytes(chunk[32:36], 'little')


    def readStrf(s, data, start, end, info):
        """Reads the strf.

        Args:
            data (dict): a plain dictionary of fields (the JSON of a file or of
                         a request)
            start (int): the offset of the box in the file in bytes
            end (int): the offset of the end of the box in bytes
            info (dict): the dictionary with the details of the object
        """
        streamType = info.get('streamType')
        chunk = data[start:min(end, start + 40)]
        if streamType == 'vids' and len(chunk) >= 20:
            width = int.from_bytes(chunk[4:8], 'little', signed=True)
            height = int.from_bytes(chunk[8:12], 'little', signed=True)
            if width:
                info['width'] = width
            if height:
                info['height'] = abs(height)
            tag = chunk[16:20].decode('latin-1', 'ignore').strip('\x00 ')
            if tag and tag in AlbumsBlobsVideoMeta.AVI_CODECS:
                info['codec'] = AlbumsBlobsVideoMeta.AVI_CODECS[tag]
                info['codecTag'] = tag
        elif streamType == 'auds' and len(chunk) >= 16:
            info['hasAudio'] = True
            audio = {}
            rate = int.from_bytes(chunk[4:8], 'little')
            channels = int.from_bytes(chunk[2:4], 'little')
            if channels:
                audio['channels'] = channels
            if rate:
                audio['sampleRate'] = rate
            avg = int.from_bytes(chunk[8:12], 'little')
            if avg:
                audio['bitrate'] = int(round(avg * 8 / 1000.0))
            if audio:
                info['audio'] = audio


    def buildAvi(s, info):
        """Builds the avi.

        Args:
            info (dict): the dictionary with the details of the object
        Returns:
            dict: the build avi
        """
        result = {'container': 'avi'}
        scale = info.get('streamScale') or 0
        rate = info.get('streamRate') or 0
        if scale and rate and 'fps' not in info:
            result['fps'] = round(rate / float(scale), 2)
        for key in ('duration', 'width', 'height', 'fps', 'codec',
                    'codecTag'):
            if info.get(key) is not None:
                result[key] = info[key]
        if info.get('hasAudio'):
            result['hasAudio'] = True
            if info.get('audio'):
                result['audio'] = info['audio']
        else:
            result['hasAudio'] = False
        return result


    # ----- ffprobe -----

    def fromProbe(s, data):
        """Returns the from probe.

        Args:
            data (dict): a plain dictionary of fields (the JSON of a file or of
                         a request)
        Returns:
            dict: the from probe
        """
        result = {}
        fmt = data.get('format') or {}
        names = str(fmt.get('format_name') or '').lower()
        container = s.probeContainer(names)
        if container:
            result['container'] = container
        duration = s.toFloat(fmt.get('duration'))
        if duration:
            result['duration'] = round(duration, 3)
        bitrate = s.toFloat(fmt.get('bit_rate'))
        if bitrate:
            result['bitrate'] = int(round(bitrate / 1000.0))
        for stream in (data.get('streams') or []):
            kind = stream.get('codec_type')
            if kind == 'video' and 'codec' not in result:
                s.applyProbeVideo(result, stream)
            elif kind == 'audio' and 'hasAudio' not in result:
                s.applyProbeAudio(result, stream)
        if 'hasAudio' not in result:
            result['hasAudio'] = False
        s.applyTags(result, fmt.get('tags') or {})
        return result


    def probeContainer(s, names):
        """Probes the container.

        Args:
            names (list): the names
        Returns:
            str: the probe container
        """
        if 'mp4' in names or 'mov' in names or '3gp' in names:
            return 'mp4'
        if 'matroska' in names or 'webm' in names:
            return 'mkv'
        if 'avi' in names:
            return 'avi'
        return ''


    def applyProbeVideo(s, result, stream):
        """Applies the probe video.

        Args:
            result (dict): the dictionary with the fields of the result
            stream (dict): the description of the stream collected so far
        """
        codec = stream.get('codec_name')
        if codec:
            result['codec'] = str(codec)
        tag = stream.get('codec_tag_string')
        if tag and tag != '[0][0][0][0]':
            result['codecTag'] = str(tag)
        for key in ('profile', 'pix_fmt'):
            if stream.get(key):
                result['profile' if key == 'profile' else 'pixFmt'] = str(
                    stream[key])
        for key in ('width', 'height'):
            if stream.get(key):
                result[key] = int(stream[key])
        fps = s.probeFps(stream)
        if fps:
            result['fps'] = fps
        rotation = s.probeRotation(stream)
        if rotation is not None:
            result['rotation'] = rotation


    def probeFps(s, stream):
        """Probes the fps.

        Args:
            stream (dict): the description of the stream collected so far
        Returns:
            float or None: the probe fps
        """
        for key in ('avg_frame_rate', 'r_frame_rate'):
            raw = str(stream.get(key) or '')
            if '/' not in raw:
                continue
            num, den = raw.split('/', 1)
            try:
                num, den = float(num), float(den)
            except ValueError:
                continue
            if num > 0 and den > 0:
                return round(num / den, 2)
        return None


    def probeRotation(s, stream):
        """Probes the rotation.

        Args:
            stream (dict): the description of the stream collected so far
        Returns:
            int or None: the probe rotation
        """
        tags = stream.get('tags') or {}
        if tags.get('rotate') is not None:
            try:
                return int(float(tags['rotate'])) % 360
            except (TypeError, ValueError):
                pass
        for item in (stream.get('side_data_list') or []):
            if item.get('rotation') is not None:
                try:
                    return int(float(item['rotation'])) % 360
                except (TypeError, ValueError):
                    pass
        return None


    def applyProbeAudio(s, result, stream):
        """Applies the probe audio.

        Args:
            result (dict): the dictionary with the fields of the result
            stream (dict): the description of the stream collected so far
        """
        result['hasAudio'] = True
        audio = {}
        if stream.get('codec_name'):
            audio['codec'] = str(stream['codec_name'])
        if stream.get('channels'):
            audio['channels'] = int(stream['channels'])
        if stream.get('sample_rate'):
            try:
                audio['sampleRate'] = int(stream['sample_rate'])
            except (TypeError, ValueError):
                pass
        bitrate = s.toFloat(stream.get('bit_rate'))
        if bitrate:
            audio['bitrate'] = int(round(bitrate / 1000.0))
        if audio:
            result['audio'] = audio


    # ----- tags and dates (shared by all containers) -----

    def applyTags(s, result, tags):
        """Applies the tags.

        Args:
            result (dict): the dictionary with the fields of the result
            tags (list or str): the tags (a list or a line with commas); None
                                keeps the current ones
        """
        low = {}
        for key, value in (tags or {}).items():
            if value is None:
                continue
            low[str(key).lower()] = str(value).strip()
        for key, field in (
                ('title', 'title'), ('artist', 'artist'),
                ('comment', 'comment'), ('description', 'comment'),
                ('encoder', 'encoder'), ('encoded_by', 'encoder')):
            if low.get(key) and field not in result:
                result[field] = low[key]
        make = low.get('com.apple.quicktime.make') or low.get('make') or \
            ''
        model = low.get('com.apple.quicktime.model') or low.get('model') \
            or ''
        software = low.get('com.apple.quicktime.software') or \
            low.get('software') or ''
        if make:
            result['cameraMake'] = make
        if model:
            result['cameraModel'] = model
        if software:
            result['software'] = software
        location = (low.get('com.apple.quicktime.location.iso6709') or
                    low.get('location') or '')
        if location:
            gps = s.parseIso6709(location)
            if gps:
                result['gps'] = gps
        dateRaw = (low.get('com.apple.quicktime.creationdate') or
                   low.get('date') or '')
        if dateRaw:
            s.applyDate(result, dateRaw)
        elif low.get('creation_time'):
            s.applyDate(result, low['creation_time'], utc=True)


    def parseIso6709(s, text):
        """Parses the iso6709.

        Args:
            text (str): the text to work with
        Returns:
            dict or None: the parse iso6709
        """
        m = AlbumsBlobsVideoMeta.ISO6709_RE.match(str(text or '').strip())
        if not m:
            return None
        try:
            lat = float(m.group(1))
            lon = float(m.group(2))
        except (TypeError, ValueError):
            return None
        if abs(lat) > 90 or abs(lon) > 180:
            return None
        if abs(lat) < 0.000001 and abs(lon) < 0.000001:
            return None
        result = {'lat': round(lat, 6), 'lon': round(lon, 6)}
        if m.group(3):
            try:
                result['alt'] = round(float(m.group(3)), 1)
            except (TypeError, ValueError):
                pass
        return result


    def applyDate(s, result, raw, utc=False):
        """Applies the date.

        Args:
            result (dict): the dictionary with the fields of the result
            raw (bytes or str): the raw text or bytes to work with
            utc (bool): True to convert the date to UTC
        """
        text = str(raw or '').strip()
        m = AlbumsBlobsVideoMeta.ISO_RE.match(text)
        if not m:
            return
        year, month, day, hour, minute, second, zone = m.groups()
        local = "%s-%s-%sT%s:%s:%s" % (year, month, day, hour, minute,
                                       second)
        if zone is not None:
            result['dateRecordedRaw'] = text
            result['dateRecorded'] = local
            if zone == 'Z':
                ts = s.parseUtc(local)
                if ts:
                    result['dateRecorded'] = s.localIso(ts)
                    result['tzOffset'] = s.localOffset(ts)
            else:
                result['tzOffset'] = s.zoneMinutes(zone)
            return
        if utc:
            ts = s.parseUtc(local)
            if ts:
                result['dateRecordedRaw'] = text + 'Z'
                result['dateRecorded'] = s.localIso(ts)
                result['tzOffset'] = s.localOffset(ts)
                return
        result['dateRecordedRaw'] = text
        result['dateRecorded'] = local


    def setUnixDate(s, result, ts):
        """Sets the unix date.

        Args:
            result (dict): the dictionary with the fields of the result
            ts (int): the unix time of the record
        """
        try:
            ts = float(ts)
        except (TypeError, ValueError):
            return
        if ts < 315532800:
            return
        result['dateRecordedRaw'] = time.strftime('%Y-%m-%dT%H:%M:%SZ',
                                                  time.gmtime(ts))
        result['dateRecorded'] = s.localIso(ts)
        result['tzOffset'] = s.localOffset(ts)


    @staticmethod
    def parseUtc(local):
        """Parses the utc.

        Args:
            local (str): the path of the local (client) side
        Returns:
            int or None: the parse utc
        """
        try:
            return calendar.timegm(time.strptime(local,
                                                 '%Y-%m-%dT%H:%M:%S'))
        except (ValueError, OverflowError):
            return None


    @staticmethod
    def localIso(ts):
        """Returns the local iso.

        Args:
            ts (int): the unix time of the record
        Returns:
            str: the local iso
        """
        return time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime(ts))


    @staticmethod
    def localOffset(ts):
        """Returns the local offset.

        Args:
            ts (int): the unix time of the record
        Returns:
            int: the local offset
        """
        return int(time.localtime(ts).tm_gmtoff / 60)


    @staticmethod
    def zoneMinutes(zone):
        """Returns the zone minutes.

        Args:
            zone (str): the time zone of the date ("+03:00")
        Returns:
            int or None: the zone minutes
        """
        text = str(zone or '')
        sign = -1 if text.startswith('-') else 1
        digits = text.lstrip('+-').replace(':', '')
        if len(digits) < 4:
            return None
        try:
            hours = int(digits[0:2])
            minutes = int(digits[2:4])
        except ValueError:
            return None
        return sign * (hours * 60 + minutes)


    @staticmethod
    def toFloat(value):
        """Returns the to float.

        Args:
            value (int, float or str): the raw value of the video tag
        Returns:
            float or None: the to float
        """
        try:
            return float(value)
        except (TypeError, ValueError):
            return None



    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
