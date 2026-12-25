import re
import io
import struct
from Exceptions import *
from common import *


class AlbumsBlobsExif():
    # 5.11: EXIF of a photo without external dependencies. Only the
    # head of the file is read: the EXIF block of a JPEG lives in the
    # first segments. Pillow is a fallback only (the server may have no
    # python3-pil). The result is the "exif" block of <hash>.json.
    """The EXIF parser of photos.

    Reads the EXIF block of a JPEG (APP1), PNG (eXIf), WebP (EXIF
    chunk) or TIFF file with its own code; Pillow is only a fallback
    when it is installed. Returns the plain exif block that is stored
    in the metadata of the blob. Has no domain state: it reads a file
    or a buffer and gives a dictionary.
    """
    HEAD_BYTES = 262144
    BLOCK_LIMIT = 65536
    MAX_IFD_ENTRIES = 512
    TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4,
                 10: 8, 11: 4, 12: 8}
    SIMPLE_TYPES = {1: 'B', 3: 'H', 4: 'I', 6: 'b', 8: 'h', 9: 'i',
                    11: 'f', 12: 'd'}
    TAG_EXIF_IFD = 0x8769
    TAG_GPS_IFD = 0x8825
    TAG_MAKE = 0x010f
    TAG_MODEL = 0x0110
    TAG_ORIENTATION = 0x0112
    TAG_SOFTWARE = 0x0131
    TAG_DATETIME = 0x0132
    TAG_ARTIST = 0x013b
    TAG_COPYRIGHT = 0x8298
    TAG_EXPOSURE = 0x829a
    TAG_FNUMBER = 0x829d
    TAG_ISO = 0x8827
    TAG_DATETIME_ORIGINAL = 0x9003
    TAG_DATETIME_DIGITIZED = 0x9004
    TAG_EXPOSURE_BIAS = 0x9204
    TAG_FLASH = 0x9209
    TAG_FOCAL_LENGTH = 0x920a
    TAG_WHITE_BALANCE = 0xa403
    TAG_FOCAL_LENGTH_35 = 0xa405
    TAG_LENS = 0xa434
    GPS_LAT_REF = 0x0001
    GPS_LAT = 0x0002
    GPS_LON_REF = 0x0003
    GPS_LON = 0x0004
    GPS_ALT_REF = 0x0005
    GPS_ALT = 0x0006
    DATE_RE = re.compile(r'^(\d{4})[:\-/](\d{2})[:\-/](\d{2})[T ]'
                         r'(\d{2}):(\d{2}):(\d{2})')
    TEXTS_IFD0 = ((TAG_MAKE, 'cameraMake'), (TAG_MODEL, 'cameraModel'),
                  (TAG_SOFTWARE, 'software'), (TAG_ARTIST, 'artist'),
                  (TAG_COPYRIGHT, 'copyright'))
    TEXTS_EXIF = ((TAG_LENS, 'lens'),)

    def __init__(s, blobs):
        """Creates the object.

        Args:
            blobs (AlbumsBlobs): the registry of the media blobs
        """
        s._name = 'exif'
        s.blobs = blobs
        s.log = blobs.log

    def name(s):
        return s._name


    def fromFile(s, path):
        """Returns the from file.

        Args:
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
        Returns:
            str: the from file
        """
        try:
            with open(path, 'rb') as f:
                head = f.read(AlbumsBlobsExif.HEAD_BYTES)
        except OSError as e:
            s.log.info("can't read EXIF of %s: %s" % (path, e))
            return {}
        return s.fromBody(head)


    def fromBody(s, body):
        """Returns the from body.

        Args:
            body (bytes): the whole content of the small file
        Returns:
            dict: the from body
        """
        if not body:
            return {}
        try:
            if body[:2] == b'\xff\xd8':
                return s.fromJpeg(body)
            if body[:8] == b'\x89PNG\r\n\x1a\n':
                return s.fromPng(body)
            if body[:4] == b'RIFF' and body[8:12] == b'WEBP':
                return s.fromWebp(body)
            if body[:4] in (b'II*\x00', b'MM\x00*'):
                return s.fromTiff(body)
        except Exception as e:
            s.log.info("can't parse EXIF: %s" % e)
            return s.fromPillow(body)
        return s.fromPillow(body)


    def fromJpeg(s, body):
        """Returns the from jpeg.

        Args:
            body (bytes): the whole content of the small file
        Returns:
            dict: the from jpeg
        """
        # JPEG segments: FF E1 "Exif\0\0" + TIFF structure
        i = 2
        while i + 4 <= len(body):
            if body[i] != 0xff:
                i += 1
                continue
            marker = body[i + 1]
            if marker in (0xd8, 0x01) or 0xd0 <= marker <= 0xd7:
                i += 2
                continue
            if marker == 0xda:
                break
            segLen = int.from_bytes(body[i + 2:i + 4], 'big')
            if segLen < 2:
                break
            seg = body[i + 4:i + 2 + segLen]
            if marker == 0xe1 and seg[:6] == b'Exif\x00\x00':
                return s.fromTiff(
                    seg[6:6 + AlbumsBlobsExif.BLOCK_LIMIT])
            i += 2 + segLen
        return {}


    def fromPng(s, body):
        """Returns the from png.

        Args:
            body (bytes): the whole content of the small file
        Returns:
            dict: the from png
        """
        i = 8
        while i + 12 <= len(body):
            length = int.from_bytes(body[i:i + 4], 'big')
            kind = body[i + 4:i + 8]
            data = body[i + 8:i + 8 + length]
            if kind == b'eXIf':
                if data[:6] == b'Exif\x00\x00':
                    data = data[6:]
                return s.fromTiff(data[:AlbumsBlobsExif.BLOCK_LIMIT])
            if kind == b'IEND':
                break
            i += 12 + length
        return {}


    def fromWebp(s, body):
        """Returns the from webp.

        Args:
            body (bytes): the whole content of the small file
        Returns:
            dict: the from webp
        """
        i = 12
        while i + 8 <= len(body):
            kind = body[i:i + 4]
            size = int.from_bytes(body[i + 4:i + 8], 'little')
            data = body[i + 8:i + 8 + size]
            if kind == b'EXIF':
                if data[:6] == b'Exif\x00\x00':
                    data = data[6:]
                return s.fromTiff(data[:AlbumsBlobsExif.BLOCK_LIMIT])
            i += 8 + size + (size & 1)
        return {}


    def fromTiff(s, data):
        """Returns the from tiff.

        Args:
            data (dict): a plain dictionary of fields (the JSON of a file or of
                         a request)
        Returns:
            dict: the from tiff
        """
        # TIFF: II (little endian) or MM (big endian), 42, IFD0 offset
        if len(data) < 8:
            return {}
        if data[:2] == b'II':
            endian = 'little'
        elif data[:2] == b'MM':
            endian = 'big'
        else:
            return {}
        if int.from_bytes(data[2:4], endian) != 42:
            return {}
        offset = int.from_bytes(data[4:8], endian)
        tags0 = s.readIfd(data, offset, endian)
        tagsExif = {}
        tagsGps = {}
        exifOffset = tags0.get(AlbumsBlobsExif.TAG_EXIF_IFD)
        gpsOffset = tags0.get(AlbumsBlobsExif.TAG_GPS_IFD)
        if isinstance(exifOffset, int):
            tagsExif = s.readIfd(data, exifOffset, endian)
        if isinstance(gpsOffset, int):
            tagsGps = s.readIfd(data, gpsOffset, endian)
        return s.build(tags0, tagsExif, tagsGps)


    def readIfd(s, data, offset, endian):
        """Reads the ifd.

        Args:
            data (dict): a plain dictionary of fields (the JSON of a file or of
                         a request)
            offset (int): how many rows to skip from the start
            endian (str): the byte order of the TIFF data: "little" or "big"
        Returns:
            dict: the read ifd
        """
        tags = {}
        if offset <= 0 or offset + 2 > len(data):
            return tags
        count = int.from_bytes(data[offset:offset + 2], endian)
        if count > AlbumsBlobsExif.MAX_IFD_ENTRIES:
            return tags
        for n in range(count):
            entry = offset + 2 + n * 12
            if entry + 12 > len(data):
                break
            tag = int.from_bytes(data[entry:entry + 2], endian)
            fmt = int.from_bytes(data[entry + 2:entry + 4], endian)
            cnt = int.from_bytes(data[entry + 4:entry + 8], endian)
            raw = data[entry + 8:entry + 12]
            value = s.readValue(data, fmt, cnt, raw, endian)
            if value is not None:
                tags[tag] = value
        return tags


    def readValue(s, data, fmt, cnt, raw, endian):
        """Reads the value.

        Args:
            data (dict): a plain dictionary of fields (the JSON of a file or of
                         a request)
            fmt (str): the format string with %s placeholders
            cnt (int): the counter to add to
            raw (bytes or str): the raw text or bytes to work with
            endian (str): the byte order of the TIFF data: "little" or "big"
        Returns:
            int, str or bytes: the read value
        """
        size = AlbumsBlobsExif.TYPE_SIZE.get(fmt)
        if not size or cnt <= 0:
            return None
        total = size * cnt
        if total > AlbumsBlobsExif.BLOCK_LIMIT:
            return None
        if total <= 4:
            chunk = raw[:total]
        else:
            offset = int.from_bytes(raw, endian)
            chunk = data[offset:offset + total]
        if len(chunk) < total:
            return None
        return s.decodeValue(chunk, fmt, cnt, endian)


    def decodeValue(s, chunk, fmt, cnt, endian):
        """Decodes the value.

        Args:
            chunk (bytes): the next chunk of the body
            fmt (str): the format string with %s placeholders
            cnt (int): the counter to add to
            endian (str): the byte order of the TIFF data: "little" or "big"
        Returns:
            str, int, tuple or None: the decode value
        """
        if fmt == 2:
            text = chunk.split(b'\x00')[0]
            return text.decode('utf-8', 'replace').strip()
        prefix = '<' if endian == 'little' else '>'
        simple = AlbumsBlobsExif.SIMPLE_TYPES.get(fmt)
        if simple:
            values = struct.unpack('%s%d%s' % (prefix, cnt, simple),
                                   chunk)
            return values[0] if cnt == 1 else list(values)
        if fmt == 7:
            values = list(chunk)
            return values[0] if cnt == 1 else values
        if fmt in (5, 10):
            code = 'I' if fmt == 5 else 'i'
            raw = struct.unpack('%s%d%s' % (prefix, cnt * 2, code),
                                chunk)
            pairs = []
            for i in range(cnt):
                pairs.append((raw[i * 2], raw[i * 2 + 1]))
            return pairs[0] if cnt == 1 else pairs
        return None


    def fromPillow(s, body):
        """Returns the from pillow.

        Args:
            body (bytes): the whole content of the small file
        Returns:
            dict: the from pillow
        """
        # Fallback: Pillow, when it is installed
        try:
            from PIL import Image
            img = Image.open(io.BytesIO(body))
            exif = img.getexif()
        except Exception as e:
            s.log.info("can't read EXIF with Pillow: %s" % e)
            return {}
        if not exif:
            return {}
        tags0 = s.pillowDict(exif)
        tagsExif = {}
        tagsGps = {}
        try:
            tagsExif = s.pillowDict(exif.get_ifd(
                AlbumsBlobsExif.TAG_EXIF_IFD))
        except Exception:
            tagsExif = {}
        try:
            tagsGps = s.pillowDict(exif.get_ifd(
                AlbumsBlobsExif.TAG_GPS_IFD))
        except Exception:
            tagsGps = {}
        return s.build(tags0, tagsExif, tagsGps)


    def pillowDict(s, exif):
        """Returns the pillow dict.

        Args:
            exif (dict): the parsed exif block of the photo
        Returns:
            dict: the pillow dict
        """
        rows = {}
        try:
            items = list(exif.items())
        except Exception:
            return rows
        for tag, value in items:
            converted = s.pillowValue(value)
            if converted is not None:
                rows[int(tag)] = converted
        return rows


    def pillowValue(s, value):
        """Returns the pillow value.

        Args:
            value (int, str, bytes or None): the raw value of the TIFF tag as
                                             it is stored in the file
        Returns:
            tuple or None: the pillow value
        """
        if hasattr(value, 'numerator') and hasattr(value, 'denominator'):
            try:
                return (int(value.numerator), int(value.denominator))
            except Exception:
                return None
        if isinstance(value, (list, tuple)):
            result = []
            for item in value:
                converted = s.pillowValue(item)
                if converted is None:
                    return None
                result.append(converted)
            return result
        if isinstance(value, bytes):
            return value.decode('utf-8', 'replace').strip('\x00 ')
        if isinstance(value, (str, int, float)):
            return value
        return None


    def build(s, tags0, tagsExif, tagsGps):
        """Builds the object.

        Args:
            tags0 (dict): the tag dictionary of the main IFD of the TIFF
            tagsExif (dict): the tag dictionary of the Exif IFD
            tagsGps (dict): the tag dictionary of the GPS IFD
        Returns:
            dict: the build
        """
        result = {}
        dateRaw = s.text(tagsExif, (AlbumsBlobsExif.TAG_DATETIME_ORIGINAL,
                                    AlbumsBlobsExif.TAG_DATETIME_DIGITIZED))
        if not dateRaw:
            dateRaw = s.text(tags0, (AlbumsBlobsExif.TAG_DATETIME,))
        if dateRaw and not dateRaw.startswith('0000'):
            result['dateTakenRaw'] = dateRaw
            iso = s.isoDate(dateRaw)
            if iso:
                result['dateTaken'] = iso
        for tag, key in AlbumsBlobsExif.TEXTS_IFD0:
            text = s.cleanText(tags0.get(tag))
            if text:
                result[key] = text
        for tag, key in AlbumsBlobsExif.TEXTS_EXIF:
            text = s.cleanText(tagsExif.get(tag))
            if text:
                result[key] = text
        exposure = s.ratio(tagsExif.get(AlbumsBlobsExif.TAG_EXPOSURE))
        if exposure:
            text = s.exposureText(exposure)
            if text:
                result['exposure'] = text
        fnumber = s.ratio(tagsExif.get(AlbumsBlobsExif.TAG_FNUMBER))
        if fnumber:
            result['fnumber'] = round(fnumber, 2)
        iso = s.number(tagsExif.get(AlbumsBlobsExif.TAG_ISO))
        if iso is not None and iso > 0:
            result['iso'] = int(iso)
        focal = s.ratio(tagsExif.get(AlbumsBlobsExif.TAG_FOCAL_LENGTH))
        if focal:
            result['focalLength'] = round(focal, 1)
        focal35 = s.number(tagsExif.get(
            AlbumsBlobsExif.TAG_FOCAL_LENGTH_35))
        if focal35:
            result['focalLength35'] = int(focal35)
        orientation = s.number(tags0.get(
            AlbumsBlobsExif.TAG_ORIENTATION))
        if orientation in (1, 2, 3, 4, 5, 6, 7, 8):
            result['orientation'] = int(orientation)
        flash = s.number(tagsExif.get(AlbumsBlobsExif.TAG_FLASH))
        if flash is not None:
            result['flash'] = int(flash)
        bias = s.ratio(tagsExif.get(AlbumsBlobsExif.TAG_EXPOSURE_BIAS))
        if bias is not None:
            result['exposureBias'] = round(bias, 2)
        whiteBalance = s.number(tagsExif.get(
            AlbumsBlobsExif.TAG_WHITE_BALANCE))
        if whiteBalance is not None:
            result['whiteBalance'] = int(whiteBalance)
        gps = s.buildGps(tagsGps)
        if gps:
            result['gps'] = gps
        return result


    def buildGps(s, tags):
        """Builds the gps.

        Args:
            tags (list or str): the tags (a list or a line with commas); None
                                keeps the current ones
        Returns:
            dict: the build gps
        """
        if not tags:
            return {}
        lat = s.dms(tags.get(AlbumsBlobsExif.GPS_LAT))
        lon = s.dms(tags.get(AlbumsBlobsExif.GPS_LON))
        if lat is None or lon is None:
            return {}
        latRef = s.cleanText(tags.get(AlbumsBlobsExif.GPS_LAT_REF)).upper()
        lonRef = s.cleanText(tags.get(AlbumsBlobsExif.GPS_LON_REF)).upper()
        if latRef.startswith('S'):
            lat = -lat
        if lonRef.startswith('W'):
            lon = -lon
        if abs(lat) > 90 or abs(lon) > 180:
            return {}
        if abs(lat) < 0.000001 and abs(lon) < 0.000001:
            return {}
        result = {'lat': round(lat, 6), 'lon': round(lon, 6)}
        alt = s.ratio(tags.get(AlbumsBlobsExif.GPS_ALT))
        if alt:
            if s.number(tags.get(AlbumsBlobsExif.GPS_ALT_REF)) == 1:
                alt = -alt
            result['alt'] = round(alt, 1)
        return result


    def dms(s, value):
        """Returns the dms.

        Args:
            value (int, str, bytes or None): the raw value of the TIFF tag as
                                             it is stored in the file
        Returns:
            float or None: the dms
        """
        # degrees, minutes, seconds (three rationals) -> degrees
        if value is None:
            return None
        if isinstance(value, (int, float)):
            return float(value)
        if not isinstance(value, (list, tuple)) or not value:
            return None
        if isinstance(value[0], (list, tuple)):
            parts = value[:3]
        elif len(value) == 2:
            return s.ratio(value)
        else:
            parts = value[:3]
        total = 0.0
        scale = 1.0
        for item in parts:
            if isinstance(item, (list, tuple)):
                part = s.ratio(item)
            elif isinstance(item, (int, float)):
                part = float(item)
            else:
                part = None
            if part is None:
                return None
            total += part / scale
            scale *= 60.0
        return total


    def number(s, value):
        """Returns the number.

        Args:
            value (int, str, bytes or None): the raw value of the TIFF tag as
                                             it is stored in the file
        Returns:
            float or None: the number
        """
        if isinstance(value, (list, tuple)):
            if not value or isinstance(value[0], (list, tuple)):
                return None
            value = value[0]
        if isinstance(value, bool):
            return None
        if isinstance(value, (int, float)):
            return value
        return None


    def ratio(s, value):
        """Returns the ratio.

        Args:
            value (int, str, bytes or None): the raw value of the TIFF tag as
                                             it is stored in the file
        Returns:
            float or None: the ratio
        """
        # RATIONAL: (num, den), a list of them, or a plain number
        if isinstance(value, (list, tuple)):
            if not value:
                return None
            if isinstance(value[0], (list, tuple)):
                value = value[0]
            if not isinstance(value, (list, tuple)):
                return float(value)
            if len(value) < 2:
                return None
            num, den = value[0], value[1]
            if not den:
                return None
            try:
                return float(num) / float(den)
            except (TypeError, ValueError, ZeroDivisionError):
                return None
        if isinstance(value, bool):
            return None
        if isinstance(value, (int, float)):
            return float(value)
        return None


    def exposureText(s, value):
        """Returns the exposure text.

        Args:
            value (int, str, bytes or None): the raw value of the TIFF tag as
                                             it is stored in the file
        Returns:
            str: the exposure text
        """
        if value <= 0:
            return None
        if value < 1:
            return "1/%d" % int(round(1.0 / value))
        if abs(value - round(value)) < 0.05:
            return "%d" % int(round(value))
        return "%g" % round(value, 1)


    def text(s, tags, keys):
        """Returns the text.

        Args:
            tags (list or str): the tags (a list or a line with commas); None
                                keeps the current ones
            keys (list): the keys of the fields
        Returns:
            str: the text
        """
        for key in keys:
            value = s.cleanText(tags.get(key))
            if value:
                return value
        return ''


    def cleanText(s, value):
        """Cleans the text.

        Args:
            value (int, str, bytes or None): the raw value of the TIFF tag as
                                             it is stored in the file
        Returns:
            str: the clean text
        """
        if value is None:
            return ''
        if isinstance(value, bytes):
            value = value.decode('utf-8', 'replace')
        if isinstance(value, (list, tuple)):
            if not value:
                return ''
            return s.cleanText(value[0])
        if not isinstance(value, str):
            return ''
        return value.replace('\x00', '').strip()


    def isoDate(s, raw):
        """Returns the iso date.

        Args:
            raw (bytes or str): the raw text or bytes to work with
        Returns:
            bool: True or False: the answer of the check "iso date"
        """
        # "2017:10:23 20:16:54" -> "2017-10-23T20:16:54"
        m = AlbumsBlobsExif.DATE_RE.match(str(raw or '').strip())
        if not m:
            return None
        year, month, day, hour, minute, second = m.groups()
        if int(year) < 1900 or not 1 <= int(month) <= 12 or \
                not 1 <= int(day) <= 31:
            return None
        return "%s-%s-%sT%s:%s:%s" % (year, month, day, hour, minute,
                                      second)



    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
