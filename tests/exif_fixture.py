# -*- coding: utf-8 -*-
# Test fixtures for the photo/video metadata (todo4): a hand-built EXIF
# block (TIFF structure), a JPEG with it in APP1, a PNG with an eXIf
# chunk and a minimal WebP container with an EXIF chunk. The structures
# are assembled here, not by the code under test.
import struct
import zlib

EXIF_VALUES = {
    'dateTakenRaw': '2017:10:23 20:16:54',
    'dateTaken': '2017-10-23T20:16:54',
    'cameraMake': 'OLYMPUS IMAGING CORP.',
    'cameraModel': 'XZ-1',
    'software': 'Version 1.5',
    'exposure': '1/60',
    'fnumber': 1.8,
    'iso': 100,
    'focalLength': 6.0,
    'focalLength35': 28,
    'orientation': 1,
    'lens': '14-42mm F3.5-5.6',
    'gps': {'lat': 53.823, 'lon': 27.687, 'alt': 240.5},
}

TYPE_ASCII = 2
TYPE_SHORT = 3
TYPE_LONG = 4
TYPE_RATIONAL = 5


def ascii_(text):
    raw = text.encode('ascii') + b'\x00'
    return (TYPE_ASCII, len(raw), raw)


def short_(value):
    return (TYPE_SHORT, 1, struct.pack('<H', value))


def long_(value):
    return (TYPE_LONG, 1, struct.pack('<I', value))


def rational_(num, den):
    return (TYPE_RATIONAL, 1, struct.pack('<II', num, den))


def rationals_(pairs):
    raw = b''
    for num, den in pairs:
        raw += struct.pack('<II', num, den)
    return (TYPE_RATIONAL, len(pairs), raw)


def ifdBlock(entries, start):
    # entries: list of (tag, type, count, payload); payloads longer
    # than 4 bytes are placed after the table
    tableLen = 2 + 12 * len(entries) + 4
    dataStart = start + tableLen
    table = struct.pack('<H', len(entries))
    data = b''
    for tag, fmt, count, payload in entries:
        table += struct.pack('<HHI', tag, fmt, count)
        if len(payload) <= 4:
            table += payload + b'\x00' * (4 - len(payload))
        else:
            table += struct.pack('<I', dataStart + len(data))
            data += payload
    table += struct.pack('<I', 0)
    return table + data


def exifTiff():
    # little endian TIFF: IFD0, Exif IFD, GPS IFD
    exifEntries = [
        (0x9003, *ascii_('2017:10:23 20:16:54')),
        (0x829a, *rational_(1, 60)),
        (0x829d, *rational_(18, 10)),
        (0x9204, *rational_(0, 1)),
        (0x9209, *short_(16)),
        (0x8827, *short_(100)),
        (0x920a, *rational_(60, 10)),
        (0xa403, *short_(0)),
        (0xa434, *ascii_('14-42mm F3.5-5.6')),
        (0xa405, *short_(28)),
    ]
    gpsEntries = [
        (0x0001, *ascii_('N')),
        (0x0002, *rationals_(((53, 1), (49, 1), (228, 10)))),
        (0x0003, *ascii_('E')),
        (0x0004, *rationals_(((27, 1), (41, 1), (132, 10)))),
        (0x0005, 1, 1, b'\x00'),
        (0x0006, *rational_(2405, 10)),
    ]
    ifd0Entries = [
        (0x010f, *ascii_('OLYMPUS IMAGING CORP.')),
        (0x0110, *ascii_('XZ-1')),
        (0x0112, *short_(1)),
        (0x0131, *ascii_('Version 1.5')),
        (0x8769, *long_(0)),
        (0x8825, *long_(0)),
    ]
    header = b'II' + struct.pack('<HI', 42, 8)
    ifd0Len = len(ifdBlock(ifd0Entries, 8))
    exifOffset = 8 + ifd0Len
    exifLen = len(ifdBlock(exifEntries, exifOffset))
    gpsOffset = exifOffset + exifLen
    entries0 = [row for row in ifd0Entries if row[0] not in (0x8769, 0x8825)]
    entries0.append((0x8769, *long_(exifOffset)))
    entries0.append((0x8825, *long_(gpsOffset)))
    return (header + ifdBlock(entries0, 8) +
            ifdBlock(exifEntries, exifOffset) +
            ifdBlock(gpsEntries, gpsOffset))


def jpegWithExif(base, tiff=None):
    # APP1 "Exif\0\0" right after the SOI marker
    if tiff is None:
        tiff = exifTiff()
    payload = b'Exif\x00\x00' + tiff
    segment = b'\xff\xe1' + struct.pack('>H', len(payload) + 2) + payload
    return base[:2] + segment + base[2:]


def jpegWithBrokenExif(base):
    # the APP1 declares one byte more than the file has: the parser
    # must not fail the upload
    payload = b'Exif\x00\x00II*\x00' + b'\xff' * 12
    segment = b'\xff\xe1' + struct.pack('>H', len(payload) + 2) + payload
    return base[:2] + segment + base[2:]


def pngChunk(kind, data):
    crc = zlib.crc32(kind + data) & 0xffffffff
    return struct.pack('>I', len(data)) + kind + data + \
        struct.pack('>I', crc)


def pngWithExif(base, tiff=None):
    # the eXIf chunk goes right after IHDR
    if tiff is None:
        tiff = exifTiff()
    ihdrLen = struct.unpack('>I', base[8:12])[0]
    insert = 8 + 12 + ihdrLen
    return base[:insert] + pngChunk(b'eXIf', tiff) + base[insert:]


def webpWithExif(tiff=None):
    # a minimal RIFF/WEBP container: only the EXIF chunk is needed by
    # the parser
    if tiff is None:
        tiff = exifTiff()
    chunk = b'EXIF' + struct.pack('<I', len(tiff)) + tiff
    if len(tiff) % 2:
        chunk += b'\x00'
    body = b'WEBP' + chunk
    return b'RIFF' + struct.pack('<I', len(body)) + body
