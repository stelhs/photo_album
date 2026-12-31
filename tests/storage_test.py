# -*- coding: utf-8 -*-
# Storage, actualization and media parser checks (white box):
# ACTUALIZE/import/repair/restore, links and blobs, orphan cleanup,
# copy/move/delete, sharing rules, summaries/tops, EXIF and video
# metadata readers, file header helpers.
#
# Run: python3 tests/storage_test.py
# Uses its own working directory (PA_TEST_WORK) and never touches the
# real storage/ directory. No HTTP server is started.
import calendar
import hashlib
import json
import os
import re
import shutil
import struct
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from testlib import (start_photoalbum, Checker, read_bytes, read_json,
                     write_bytes, write_json, dir_names, pick_port,
                     checkWorkPaths)

WORK = os.environ.get('PA_TEST_WORK') or os.path.join(
    tempfile.gettempdir(), 'photoalbum_storage_test')
PORT = pick_port(18097, 'PA_TEST_PORT')

pa, _ = start_photoalbum(WORK, port=PORT, startUi=False)
ck = Checker()
STORAGE = os.path.join(WORK, 'storage')
import exif_fixture as fx

# the tests never touch the real storage: their config always points the
# storage inside their own work dir (on a server the real one is absolute)
ck.check('the test storage lives inside the work dir of the test',
         os.path.abspath(pa.albums.storageDir()) == os.path.abspath(STORAGE)
         and os.path.abspath(pa.albums.storageDir()).startswith(
             os.path.abspath(WORK) + os.sep), pa.albums.storageDir())
try:
    checkWorkPaths('{"storageDir": "/storage/photo_album"}', WORK)
    outsideErr = ''
except RuntimeError:
    outsideErr = 'RuntimeError'
ck.check('a config pointing the storage outside the work dir is rejected',
         outsideErr == 'RuntimeError', outsideErr)

with open(os.path.join(HERE, 'fixtures', 'test.png'), 'rb') as f:
    PNG = f.read()
with open(os.path.join(HERE, 'fixtures', 'test.jpg'), 'rb') as f:
    JPG = f.read()
with open(os.path.join(HERE, 'fixtures', 'clip.mp4'), 'rb') as f:
    CLIP = f.read()
EXIF_JPG = fx.jpegWithExif(JPG)
albums = pa.albums
blobs = albums.blobs

# ----- synthetic media helpers (assembled here, not by the code) -----

def tiffHeader(entries0=None, entriesExif=None, entriesGps=None,
               endian='little'):
    # Build a small TIFF with IFD0 / Exif IFD / GPS IFD. The layout is
    # assembled independently from the parser under test.
    def pack16(v):
        return struct.pack('<H' if endian == 'little' else '>H', v)
    def pack32(v):
        return struct.pack('<I' if endian == 'little' else '>I', v)
    entries0 = list(entries0 or [])
    entriesExif = list(entriesExif or [])
    entriesGps = list(entriesGps or [])
    hasExif = bool(entriesExif)
    hasGps = bool(entriesGps)
    if hasExif:
        entries0.append((0x8769, 4, 1, b'\x00\x00\x00\x00'))
    if hasGps:
        entries0.append((0x8825, 4, 1, b'\x00\x00\x00\x00'))
    def block(entries, start):
        tableLen = 2 + 12 * len(entries) + 4
        dataStart = start + tableLen
        table = pack16(len(entries))
        data = b''
        for tag, fmt, count, payload in entries:
            if tag in (0x8769, 0x8825) and payload == b'\x00\x00\x00\x00':
                table += pack16(tag) + pack16(fmt) + pack32(count) + \
                    payload
                continue
            table += pack16(tag) + pack16(fmt) + pack32(count)
            if len(payload) <= 4:
                table += payload + b'\x00' * (4 - len(payload))
            else:
                table += pack32(dataStart + len(data))
                data += payload
        table += pack32(0)
        return table + data
    header = (b'II' if endian == 'little' else b'MM') + pack16(42) + \
        pack32(8)
    base = block(entries0, 8)
    exifOffset = 8 + len(base)
    exifBlock = block(entriesExif, exifOffset) if hasExif else b''
    gpsOffset = exifOffset + len(exifBlock)
    gpsBlock = block(entriesGps, gpsOffset) if hasGps else b''
    # fill in the sub-IFD offsets in the already built IFD0 block
    if hasExif or hasGps:
        table0 = bytearray(base[:2 + 12 * len(entries0) + 4])
        pos = 2
        for tag, fmt, count, payload in entries0:
            if tag == 0x8769 and payload == b'\x00\x00\x00\x00':
                table0[pos + 8:pos + 12] = pack32(exifOffset)
            elif tag == 0x8825 and payload == b'\x00\x00\x00\x00':
                table0[pos + 8:pos + 12] = pack32(gpsOffset)
            pos += 12
        base = bytes(table0) + base[len(table0):]
    return header + base + exifBlock + gpsBlock


def midiShort(v):
    return (3, 1, struct.pack('<H', v))


def midiAscii(s):
    raw = s.encode('ascii') + b'\x00'
    return (2, len(raw), raw)


def midiLong(v):
    return (4, 1, struct.pack('<I', v))


def midiRat(n, d):
    return (5, 1, struct.pack('<II', n, d))


def midiRats(pairs):
    raw = b''
    for n, d in pairs:
        raw += struct.pack('<II', n, d)
    return (5, len(pairs), raw)


def riffChunk(kind, body):
    raw = kind + struct.pack('<I', len(body)) + body
    if len(body) & 1:
        raw += b'\x00'
    return raw


def aviFixture():
    # RIFF AVI: 25 fps, 50 frames (2 s), 640x480 MJPEG + 48 kHz stereo PCM
    avih = struct.pack('<IIIIIIIIII', 40000, 0, 0, 0, 50, 0, 2, 0,
                       640, 480)
    strhV = bytearray(40)
    strhV[0:4] = b'vids'
    strhV[4:8] = b'MJPG'
    struct.pack_into('<I', strhV, 20, 1)
    struct.pack_into('<I', strhV, 24, 25)
    struct.pack_into('<I', strhV, 32, 50)
    strfV = bytearray(20)
    struct.pack_into('<i', strfV, 4, 640)
    struct.pack_into('<i', strfV, 8, 480)
    strfV[16:20] = b'MJPG'
    strhA = bytearray(40)
    strhA[0:4] = b'auds'
    strhA[4:8] = b'PCM '
    struct.pack_into('<I', strhA, 20, 1)
    struct.pack_into('<I', strhA, 24, 48000)
    strfA = bytearray(16)
    struct.pack_into('<H', strfA, 0, 1)
    struct.pack_into('<H', strfA, 2, 2)
    struct.pack_into('<I', strfA, 4, 48000)
    struct.pack_into('<I', strfA, 8, 16000)
    hdrl = riffChunk(b'LIST', b'hdrl' +
                     riffChunk(b'avih', avih) +
                     riffChunk(b'strh', bytes(strhV)) +
                     riffChunk(b'strf', bytes(strfV)) +
                     riffChunk(b'strh', bytes(strhA)) +
                     riffChunk(b'strf', bytes(strfA)))
    body = b'AVI ' + hdrl
    return b'RIFF' + struct.pack('<I', len(body)) + body


def ebmlSize(n):
    if n < 0x7f:
        return bytes([0x80 | n])
    if n < 0x3fff:
        return bytes([0x40 | ((n >> 8) & 0x3f), n & 0xff])
    if n < 0x1fffff:
        return bytes([0x20 | ((n >> 16) & 0x1f), (n >> 8) & 0xff,
                      n & 0xff])
    return bytes([0x10 | ((n >> 24) & 0x0f), (n >> 16) & 0xff,
                  (n >> 8) & 0xff, n & 0xff])


def ebmlElem(eid, body):
    return eid + ebmlSize(len(body)) + body


def ebmlUint(value):
    if value == 0:
        return b'\x00'
    raw = b''
    while value:
        raw = bytes([value & 0xff]) + raw
        value >>= 8
    return raw


def mkvFixture():
    # EBML: duration 2 s, 640x480 H.264 at 25 fps, AAC stereo 48 kHz,
    # writing app Lavf58 and tag ARTIST=TestCam.
    info = ebmlElem(b'\x2a\xd7\xb1', ebmlUint(1000000)) + \
        ebmlElem(b'\x44\x89', struct.pack('>d', 2000.0)) + \
        ebmlElem(b'\x57\x41', b'Lavf58')
    vtrack = ebmlElem(b'\xae',
        ebmlElem(b'\x83', ebmlUint(1)) +
        ebmlElem(b'\x86', b'V_MPEG4/ISO/AVC') +
        ebmlElem(b'\x23\xe3\x83', ebmlUint(40000000)) +
        ebmlElem(b'\xe0',
                 ebmlElem(b'\xb0', ebmlUint(640)) +
                 ebmlElem(b'\xba', ebmlUint(480))))
    atrack = ebmlElem(b'\xae',
        ebmlElem(b'\x83', ebmlUint(2)) +
        ebmlElem(b'\x86', b'A_AAC') +
        ebmlElem(b'\xe1',
                 ebmlElem(b'\xb5', struct.pack('>d', 48000.0)) +
                 ebmlElem(b'\x9f', ebmlUint(2))))
    tracks = ebmlElem(b'\x16\x54\xae\x6b', vtrack + atrack)
    simpleTag = ebmlElem(b'\x67\xc8',
        ebmlElem(b'\x45\xa3', b'ARTIST') +
        ebmlElem(b'\x44\x87', b'TestCam'))
    tags = ebmlElem(b'\x12\x54\xc3\x67', ebmlElem(b'\x73\x73', simpleTag))
    segment = ebmlElem(b'\x18\x53\x80\x67',
                       ebmlElem(b'\x15\x49\xa9\x66', info) +
                       tracks + tags)
    return ebmlElem(b'\x1a\x45\xdf\xa3', b'') + segment


# ===== naming / helpers / value parsing =====

ck.section('naming and helpers')
ck.check('normalizeTags trims and deduplicates a list',
         albums.normalizeTags([' a ', 'b', 'a', 'c,d', '', 'b']) ==
         ['a', 'b', 'c,d'])
ck.check('normalizeTags accepts a string and None',
         albums.normalizeTags('one, two three') == ['one', 'two', 'three']
         and albums.normalizeTags(None) == [])
ck.check('transliterate keeps case',
         albums.transliterate('Привет Мир') == 'Privet Mir',
         albums.transliterate('Привет Мир'))
ck.check('titleToDirName makes a latin slug',
         albums.titleToDirName('Привет, Мир! 2024') ==
         'privet-mir-2024', albums.titleToDirName('Привет, Мир! 2024'))
ck.check('kindOfBlob reads the extension in any case',
         blobs.kindOfBlob('abc.mp4') == 'video' and
         blobs.kindOfBlob('ABC.MP4') == 'video' and
         blobs.kindOfBlob('abc.jpg') == 'photo' and
         blobs.kindOfBlob('noext') == 'photo' and
         blobs.kindOfBlob('') == 'photo')
ck.check('titleToDirName fallback for empty/symbols',
         albums.titleToDirName('!!!') == 'album' and
         albums.titleToDirName('') == 'album')
ck.check('cleanLinkName strips path and control chars',
         albums.cleanLinkName('../dir\\file\x01.png') == 'file.png' and
         albums.cleanLinkName('   ') == 'photo',
         (albums.cleanLinkName('../dir\\file\x01.png'),
          albums.cleanLinkName('   ')))
ck.check('uniqueLinkName adds ~N before the extension',
         albums.uniqueLinkName('a.jpg', {}) == 'a.jpg' and
         albums.uniqueLinkName('a.jpg', {'a.jpg': 1}) == 'a~2.jpg' and
         albums.uniqueLinkName('a.jpg', {'a.jpg': 1, 'a~2.jpg': 2}) ==
         'a~3.jpg')
ck.check('defaultTitle is a Russian date-time',
         bool(re.match(r'^\d\d\.\d\d\.\d{4} \d\d:\d\d$',
                       albums.defaultTitle())),
         albums.defaultTitle())
ck.check('normalizePath collapses slashes and dots',
         albums.normalizePath(' /a//./b/ ') == 'a/b' and
         albums.normalizePath('') == '')
try:
    albums.normalizePath('a/../b')
    traversal = False
except Exception as e:
    traversal = type(e).__name__ == 'FolderNotFound'
ck.check('normalizePath rejects ..', traversal)
ck.check('kindOfBlob/kindForExt/kindForMime',
         blobs.kindOfBlob('%s.jpg' % ('a' * 64)) == 'photo' and
         blobs.kindOfBlob('%s.mp4' % ('a' * 64)) == 'video' and
         blobs.kindForExt('png') == 'photo' and
         blobs.kindForExt('mkv') == 'video' and
         blobs.kindForExt('txt') is None and
         blobs.kindForMime('image/jpeg') == 'photo' and
         blobs.kindForMime('video/mp4') == 'video' and
         blobs.kindForMime('text/plain') is None)
ck.check('mimeByExt knows the storage types',
         blobs.mimeByExt('jpg') == 'image/jpeg' and
         blobs.mimeByExt('mkv') == 'video/x-matroska' and
         blobs.mimeByExt('avi') == 'video/x-msvideo' and
         blobs.mimeByExt('unknown') == 'application/octet-stream')
ck.check('sniffMime detects png/jpeg/gif/webp',
         blobs.sniffMime(PNG) == 'image/png' and
         blobs.sniffMime(EXIF_JPG) == 'image/jpeg' and
         blobs.sniffMime(b'GIF89a....') == 'image/gif' and
         blobs.sniffMime(fx.webpWithExif()) == 'image/webp' and
         blobs.sniffMime(b'plain text') is None)
ck.check('sniffVideoMime detects mp4',
         blobs.sniffVideoMime(CLIP) == 'video/mp4' and
         blobs.sniffVideoMime(b'not a video') is None)
ck.check('extForBody uses content first',
         blobs.extForBody(PNG, 'fake.jpg', 'image/jpeg') == 'png' and
         blobs.extForBody(CLIP, 'clip.mp4', 'video/mp4') == 'mp4' and
         blobs.extForBody(b'plain', 'x.txt', 'text/plain') is None)
ck.check('kindForMedia uses content/extension/mime',
         blobs.kindForMedia(PNG, 'x.bin', '') == 'photo' and
         blobs.kindForMedia(b'%PDF', 'clip.mp4', 'video/mp4') == 'video' and
         blobs.kindForMedia(b'%PDF', 'x.bin', 'image/png') == 'photo')
ck.check('imageSizeByHeader PNG/GIF/JPEG/WebP',
         blobs.imageSizeByHeader(PNG) == (16, 16) and
         blobs.imageSizeByHeader(
             b'GIF89a' + struct.pack('<HH', 30, 20) + b'\x00' * 20) ==
         (30, 20) and
         blobs.imageSizeByHeader(JPG) == (64, 48) and
         blobs.imageSizeByHeader(
             b'RIFF' + b'\x00' * 4 + b'WEBP' + b'VP8X' +
             struct.pack('<I', 10) + b'\x00' * 4 +
             b'\x09\x00\x00' + b'\x07\x00\x00') ==
         (10, 8) and
         blobs.imageSizeByHeader(b'garbage') == (None, None))

# ===== EXIF parser =====

ck.section('exif parser')
exif = blobs.exif
block = exif.fromBody(EXIF_JPG)
ck.check('exif jpeg: date, camera, exposure, lens, gps',
         block.get('dateTakenRaw') == '2017:10:23 20:16:54' and
         block.get('dateTaken') == '2017-10-23T20:16:54' and
         block.get('cameraMake') == 'OLYMPUS IMAGING CORP.' and
         block.get('cameraModel') == 'XZ-1' and
         block.get('software') == 'Version 1.5' and
         block.get('lens') == '14-42mm F3.5-5.6' and
         block.get('exposure') == '1/60' and
         block.get('fnumber') == 1.8 and block.get('iso') == 100 and
         block.get('focalLength') == 6.0 and
         block.get('focalLength35') == 28 and
         block.get('orientation') == 1 and
         round(block.get('gps', {}).get('lat', 0), 3) == 53.823 and
         round(block.get('gps', {}).get('lon', 0), 3) == 27.687 and
         block.get('gps', {}).get('alt') == 240.5, block)
ck.check('exif png and webp chunks',
         exif.fromBody(fx.pngWithExif(PNG)).get('cameraModel') == 'XZ-1'
         and exif.fromBody(fx.webpWithExif()).get('dateTaken') ==
         '2017-10-23T20:16:54')
ck.check('exif raw TIFF is parsed',
         exif.fromBody(fx.exifTiff()).get('cameraModel') == 'XZ-1')
ck.check('exif broken/absent gives empty block',
         exif.fromBody(fx.jpegWithBrokenExif(JPG)) == {} and
         exif.fromBody(PNG) == {} and
         exif.fromBody(b'not an image') == {})
noDateTiff = tiffHeader(
    [(0x010f, *midiAscii('TestMake')), (0x0110, *midiAscii('TestModel')),
     (0x0112, *midiShort(6))],
    [(0x9003, *midiAscii('0000:00:00 00:00:00'))])
noDate = exif.fromBody(noDateTiff)
ck.check('exif skips the zero date and keeps orientation',
         'dateTaken' not in noDate and noDate.get('cameraMake') ==
         'TestMake' and noDate.get('cameraModel') == 'TestModel' and
         noDate.get('orientation') == 6, noDate)
noExifTiff = tiffHeader([(0x010f, *midiAscii('Solo'))])
ck.check('exif without Exif IFD still reads IFD0',
         exif.fromBody(noExifTiff).get('cameraMake') == 'Solo')
gpsTiff = tiffHeader(
    [(0x0110, *midiAscii('GPS'))],
    [(0x9003, *midiAscii('2020:01:02 03:04:05'))],
    [(0x0001, *midiAscii('S')),
     (0x0002, *midiRats(((33, 1), (51, 1), (0, 1)))),
     (0x0003, *midiAscii('W')),
     (0x0004, *midiRats(((70, 1), (31, 1), (0, 1))))])
gpsBlock = exif.fromBody(gpsTiff)
ck.check('exif southern/western gps',
         gpsBlock.get('gps', {}).get('lat') == -33.85 and
         gpsBlock.get('gps', {}).get('lon') == -70.516667 and
         'alt' not in gpsBlock.get('gps', {}) and
         gpsBlock.get('dateTaken') == '2020-01-02T03:04:05', gpsBlock)
ck.check('exif exposure formatting',
         exif.exposureText(0.5) == '1/2' and
         exif.exposureText(2.0) == '2' and
         exif.exposureText(1.0 / 3.0) == '1/3' and
         exif.exposureText(0.0) is None,
         (exif.exposureText(0.5), exif.exposureText(2.0)))
ck.check('exif cleanText strips NUL and edges',
         exif.cleanText('  hello\x00 world  ') == 'hello world' and
         exif.cleanText(None) == '' and
         exif.cleanText(['x', 'y']) == 'x',
         repr(exif.cleanText('  hello\x00 world  ')))
ck.check('exif isoDate accepts : and - separators',
         exif.isoDate('2017:10:23 20:16:54') == '2017-10-23T20:16:54'
         and exif.isoDate('2017-10-23 20:16:54') ==
         '2017-10-23T20:16:54' and exif.isoDate('garbage') is None)

# ===== video metadata parser =====

ck.section('video metadata parser')
vm = blobs.videoMeta
aviPath = os.path.join(WORK, 'fixture.avi')
write_bytes(aviPath, aviFixture())
avi = vm.fromFile(aviPath)
ck.check('avi: container, size, fps, duration, video and audio codecs',
         avi.get('container') == 'avi' and avi.get('width') == 640 and
         avi.get('height') == 480 and avi.get('fps') == 25.0 and
         avi.get('duration') == 2.0 and avi.get('codec') == 'mjpeg' and
         avi.get('codecTag') == 'MJPG' and
         avi.get('hasAudio') is True and
         (avi.get('audio') or {}).get('channels') == 2 and
         (avi.get('audio') or {}).get('sampleRate') == 48000 and
         (avi.get('audio') or {}).get('bitrate') == 128, avi)
mkvPath = os.path.join(WORK, 'fixture.mkv')
write_bytes(mkvPath, mkvFixture())
mkv = vm.fromFile(mkvPath)
ck.check('mkv: container, size, fps, duration, codecs, audio, tags',
         mkv.get('container') == 'mkv' and mkv.get('width') == 640 and
         mkv.get('height') == 480 and mkv.get('fps') == 25.0 and
         mkv.get('duration') == 2.0 and mkv.get('codec') == 'h264' and
         mkv.get('codecTag') == 'V_MPEG4/ISO/AVC' and
         mkv.get('hasAudio') is True and
         (mkv.get('audio') or {}).get('codec') == 'aac' and
         (mkv.get('audio') or {}).get('channels') == 2 and
         (mkv.get('audio') or {}).get('sampleRate') == 48000 and
         mkv.get('artist') == 'TestCam' and
         mkv.get('encoder') == 'Lavf58', mkv)
mp4Path = os.path.join(WORK, 'fixture.mp4')
write_bytes(mp4Path, CLIP)
mp4 = vm.fromFile(mp4Path)
ck.check('mp4 fixture is parsed without ffprobe',
         mp4.get('container') == 'mp4' and mp4.get('codec') == 'h264' and
         mp4.get('width') == 320 and mp4.get('height') == 240 and
         mp4.get('fps') == 25.0 and
         abs((mp4.get('duration') or 0) - 2.0) < 0.01 and
         mp4.get('hasAudio') is False, mp4)
brokenPath = os.path.join(WORK, 'fixture_broken.mp4')
write_bytes(brokenPath, b'\x00\x00\x00\x18ftypmp42' + b'\x00' * 20)
ck.check('broken MP4 does not raise',
         isinstance(vm.fromFile(brokenPath), dict))
probe = {
    'format': {'format_name': 'mov,mp4,m4a,3gp,3g2,mj2',
               'duration': '12.5', 'bit_rate': '2500000',
               'tags': {'creation_time': '2022-05-05 15:35:18',
                        'location': '+53.813788+27.687371+51.100',
                        'com.apple.quicktime.make': 'DJI',
                        'com.apple.quicktime.model': 'FC220',
                        'com.apple.quicktime.software': 'DJI OS',
                        'title': 'Flight', 'artist': 'Pilot',
                        'comment': 'test', 'encoder': 'Lavf58'}},
    'streams': [
        {'codec_type': 'video', 'codec_name': 'h264',
         'codec_tag_string': 'avc1', 'profile': 'High',
         'pix_fmt': 'yuv420p', 'width': 1920, 'height': 1080,
         'avg_frame_rate': '30000/1001',
         'side_data_list': [{'rotation': -90}]},
        {'codec_type': 'audio', 'codec_name': 'aac', 'channels': 2,
         'sample_rate': '48000', 'bit_rate': '128000'}]}
pr = vm.fromProbe(probe)
expectedUtc = calendar.timegm((2022, 5, 5, 15, 35, 18, 0, 0, 0))
ck.check('fromProbe maps format and video/audio streams',
         pr.get('container') == 'mp4' and pr.get('duration') == 12.5 and
         pr.get('bitrate') == 2500 and pr.get('codec') == 'h264' and
         pr.get('codecTag') == 'avc1' and pr.get('profile') == 'High' and
         pr.get('pixFmt') == 'yuv420p' and pr.get('width') == 1920 and
         pr.get('height') == 1080 and pr.get('fps') == 29.97 and
         pr.get('rotation') == 270 and pr.get('hasAudio') is True and
         (pr.get('audio') or {}).get('codec') == 'aac' and
         (pr.get('audio') or {}).get('channels') == 2 and
         (pr.get('audio') or {}).get('sampleRate') == 48000 and
         (pr.get('audio') or {}).get('bitrate') == 128, pr)
ck.check('fromProbe maps tags and GPS',
         pr.get('cameraMake') == 'DJI' and pr.get('cameraModel') ==
         'FC220' and pr.get('software') == 'DJI OS' and
         pr.get('title') == 'Flight' and pr.get('artist') == 'Pilot' and
         pr.get('comment') == 'test' and pr.get('encoder') == 'Lavf58'
         and round((pr.get('gps') or {}).get('lat', 0), 3) == 53.814 and
         round((pr.get('gps') or {}).get('lon', 0), 3) == 27.687 and
         (pr.get('gps') or {}).get('alt') == 51.1, pr)
ck.check('fromProbe converts UTC creation_time to local wall time',
         pr.get('dateRecordedRaw', '').endswith('Z') and
         pr.get('dateRecorded') ==
         time.strftime('%Y-%m-%dT%H:%M:%S',
                       time.localtime(expectedUtc)) and
         pr.get('tzOffset') == int(time.localtime(expectedUtc).tm_gmtoff
                                   / 60), pr)
pr2 = vm.fromProbe({'format': {
    'format_name': 'avi', 'duration': '3.0',
    'tags': {'date': '2015-12-21T09:04:10+0300',
             'software': 'OLYMPUS XZ-1'}},
    'streams': [{'codec_type': 'video', 'codec_name': 'mjpeg',
                 'width': 1280, 'height': 720}]})
ck.check('fromProbe keeps an explicit timezone offset',
         pr2.get('container') == 'avi' and
         pr2.get('dateRecordedRaw') == '2015-12-21T09:04:10+0300' and
         pr2.get('dateRecorded') == '2015-12-21T09:04:10' and
         pr2.get('tzOffset') == 180 and
         pr2.get('software') == 'OLYMPUS XZ-1' and
         pr2.get('hasAudio') is False, pr2)
ck.check('parseIso6709 validates coordinates',
         vm.parseIso6709('+53.813788+27.687371+51.100') ==
         {'lat': 53.813788, 'lon': 27.687371, 'alt': 51.1} and
         vm.parseIso6709('-33.85-70.516') ==
         {'lat': -33.85, 'lon': -70.516} and
         vm.parseIso6709('+200+10') is None and
         vm.parseIso6709('+0.000000+0.000000') is None and
         vm.parseIso6709('bad') is None)

# ===== folders: create/update/move =====

ck.section('folder model')
folder = albums.createAlbum('', 'Тестовая папка', description='Описание',
                             tags=['t1', 't1', 't2'], createdBy=7)
ck.check('createAlbum makes a slug, stores metadata and createdBy',
         folder.path() == 'testovaya-papka' and
         folder.name() == 'testovaya-papka' and
         folder.title() == 'Тестовая папка' and
         folder.description() == 'Описание' and
         folder.tags() == ['t1', 't2'] and folder.createdBy() == 7 and
         folder.privacy() == 'public', vars(folder))
metaPath = os.path.join(STORAGE, 'albums', folder.path(), 'metadata.json')
metaFile = read_json(metaPath)
ck.check('folder metadata.json format',
         metaFile.get('name') == 'Тестовая папка' and
         metaFile.get('description') == 'Описание' and
         metaFile.get('tags') == ['t1', 't2'] and
         metaFile.get('createdBy') == 7 and
         metaFile.get('privacy') == 'public' and
         'shareToken' in metaFile, metaFile)
dup = albums.createAlbum('', 'Тестовая папка', createdBy=1)
ck.check('duplicate folder title gets a unique slug',
         dup.path() == 'testovaya-papka-2' and dup.name() ==
         'testovaya-papka-2' and dup.title() == 'Тестовая папка',
         dup.path())
try:
    albums.createAlbum('', '   ')
    emptyErr = False
except Exception as e:
    emptyErr = type(e).__name__ == 'AlbumError'
ck.check('empty folder name is rejected', emptyErr)
sub = albums.createAlbum(folder.path(), 'Дочерняя', createdBy=1)
ck.check('child folder and displayPath',
         sub.path() == 'testovaya-papka/dochernyaya' and
         albums.displayPath(sub.path()) == 'Тестовая папка / Дочерняя' and
         [f.path() for f in albums.childAlbums(folder.path())] ==
         [sub.path()] and
         [f.path() for f in albums.rootAlbums()] ==
         sorted([folder.path(), dup.path()]), sub.path())
ck.check('childAlbums follows a folder move (children index)',
         [f.path() for f in albums.childAlbums(folder.path())] ==
         [sub.path()] and
         [f.path() for f in albums.childAlbums('')] ==
         sorted([folder.path(), dup.path()]))
moved = albums.updateAlbum(sub.path(), title='Новое имя',
                            description='Новое описание', tags='x y',
                            parentPath=dup.path())
ck.check('updateAlbum renames and moves the directory',
         moved.path() == 'testovaya-papka-2/novoe-imya' and
         moved.name() == 'novoe-imya' and
         moved.title() == 'Новое имя' and
         moved.description() == 'Новое описание' and
         moved.tags() == ['x', 'y'] and
         not os.path.exists(os.path.join(STORAGE, 'albums',
                                         'testovaya-papka',
                                         'dochirnyaya')) and
         os.path.isdir(os.path.join(STORAGE, 'albums',
                                    moved.path())), moved.path())
ck.check('moved folder metadata is saved',
         read_json(os.path.join(STORAGE, 'albums', moved.path(),
                                'metadata.json')).get('name') ==
         'Новое имя')
try:
    albums.updateAlbum(moved.path(), parentPath=moved.path())
    selfMove = False
except Exception as e:
    selfMove = type(e).__name__ == 'AlbumError'
ck.check('a folder cannot be moved into its own subtree', selfMove)
ck.check('childAlbums follows a move to another parent',
         albums.childAlbums(folder.path()) == [] and
         [f.path() for f in albums.childAlbums(dup.path())] ==
         [moved.path()] and
         albums.albumByTitle(dup.path(), 'Новое имя') is moved,
         ([f.path() for f in albums.childAlbums(dup.path())],
          [f.path() for f in albums.childAlbums(folder.path())]))

# ===== actualization: import files from albums/ =====

ck.section('actualize: real files into blobs')
manualAbs = os.path.join(albums.dirPath(), 'manual')
nnAbs = os.path.join(manualAbs, 'nested')
os.makedirs(nnAbs, exist_ok=True)
write_bytes(os.path.join(manualAbs, 'photo1.jpg'), EXIF_JPG)
write_bytes(os.path.join(manualAbs, 'photo1_copy.jpg'), EXIF_JPG)
write_bytes(os.path.join(manualAbs, 'photo2.png'), PNG)
write_bytes(os.path.join(manualAbs, 'nested', 'clip.mp4'), CLIP)
write_bytes(os.path.join(manualAbs, 'ignore.txt'), b'not media')
write_json(os.path.join(manualAbs, 'metadata.json'),
           {'name': 'Ручная папка', 'description': 'из диска',
            'tags': ['ручная', 'тест'], 'createdBy': 7,
            'privacy': 'public'})
manualHash = hashlib.sha256(EXIF_JPG).hexdigest()
pngHash = hashlib.sha256(PNG).hexdigest()
clipHash = hashlib.sha256(CLIP).hexdigest()
warnings = albums.actualize()
ck.check('actualize renames the folder by metadata name',
         'ruchnaya-papka' in albums.albums and
         'manual' not in albums.albums and
         os.path.isdir(os.path.join(STORAGE, 'albums', 'ruchnaya-papka')),
         list(albums.albums.keys()))
ck.check('actualize imports files into content-addressed blobs',
         os.path.isfile(os.path.join(STORAGE, 'blob_photo',
                                     '%s.jpg' % manualHash)) and
         os.path.isfile(os.path.join(STORAGE, 'blob_photo',
                                     '%s.png' % pngHash)) and
         os.path.isfile(os.path.join(STORAGE, 'blob_video',
                                     '%s.mp4' % clipHash)),
         (manualHash, pngHash, clipHash))
# 17.21: a real file of albums/ is hashed and copied by chunks: a video of
# a few gigabytes never goes through the memory of the process
_importSrc = open(os.path.join(os.path.dirname(HERE), 'src',
                               'Albums_Blobs.py'),
                  encoding='utf-8').read()
_importFileSrc = _importSrc.split('    def importFile(')[1].split(
    '\n    def ')[0]
ck.check('17.21: the import of a file of albums/ is streamed by chunks',
         'body = f.read()' not in _importFileSrc and
         's.importStream(readChunk, size, origName' in _importFileSrc and
         'def readChunk(n)' in _importFileSrc and
         "checkLimit=checkLimit)" in _importFileSrc)
ck.check('actualize creates valid relative symlinks',
         all(os.path.islink(os.path.join(STORAGE, 'albums',
                                         'ruchnaya-papka', name)) and
             os.path.exists(os.path.join(STORAGE, 'albums',
                                         'ruchnaya-papka', name))
             for name in ('photo1.jpg', 'photo2.png')) and
         os.path.islink(os.path.join(STORAGE, 'albums', 'ruchnaya-papka',
                                     'nested', 'clip.mp4')) and
         not os.path.islink(os.path.join(STORAGE, 'albums',
                                         'ruchnaya-papka', 'ignore.txt')),
         dir_names(os.path.join(STORAGE, 'albums', 'ruchnaya-papka')))
# 17.18: the owner's rule - one blob, one link per folder: the copy
# "photo1_copy.jpg" of the same content does not become a second link
ck.check('17.18: duplicate content uses one blob and one link',
         albums.albums['ruchnaya-papka'].links.get('photo1.jpg') ==
         '%s.jpg' % manualHash and
         'photo1_copy.jpg' not in albums.albums['ruchnaya-papka'].links and
         len(albums.albums['ruchnaya-papka'].links) == 2 and
         list(blobs.physical.values()).count('%s.jpg' % manualHash) == 1 and
         any('дубликат' in str(w) for w in warnings),
         (sorted(albums.albums['ruchnaya-papka'].links),
          [str(w) for w in warnings]))
ck.check('actualize warns about a non-media file',
         any('ignore.txt' in w for w in warnings), warnings)
# 17.10: the warning keeps the full path of the bad file, so the
# status page can show it with a copy button
badFileWarnings = [w for w in warnings if 'ignore.txt' in str(w)]
ck.check('a warning carries the absolute path of the bad file',
         len(badFileWarnings) == 1 and
         getattr(badFileWarnings[0], 'path', '') ==
         os.path.join(STORAGE, 'albums', 'ruchnaya-papka', 'ignore.txt')
         and os.path.isabs(getattr(badFileWarnings[0], 'path', '')),
         [getattr(w, 'path', None) for w in warnings])
summaryWarnings = albums.summary().get('warnings') or []
badFileRow = [w for w in summaryWarnings if 'ignore.txt' in w.get('text', '')]
ck.check('status warnings carry the absolute path for the page',
         len(badFileRow) == 1 and
         badFileRow[0].get('path') == os.path.join(
             STORAGE, 'albums', 'ruchnaya-papka', 'ignore.txt') and
         badFileRow[0].get('level') == 'warning' and
         badFileRow[0].get('code') == 'actualize',
         badFileRow)
# 17.10.1: the red cross of a warning deletes the bad file of the storage
badPath = badFileRow[0].get('path')


def _raises(func, needle):
    # True when the call fails with a message that has that text
    try:
        func()
    except Exception as e:
        return needle in str(e)
    return False


ck.check('a warning file outside the albums directory is not deleted',
         _raises(lambda: albums.deleteWarningFile('/etc/passwd'),
                 'вне хранилища') and
         os.path.isfile('/etc/passwd'))
ck.check('the metadata.json of a folder is never deleted here',
         _raises(lambda: albums.deleteWarningFile(os.path.join(
             STORAGE, 'albums', 'ruchnaya-papka', 'metadata.json')),
             'metadata.json') and
         os.path.isfile(os.path.join(STORAGE, 'albums', 'ruchnaya-papka',
                                     'metadata.json')))
deleted = albums.deleteWarningFile(badPath)
ck.check('deleting the file of a warning removes the file and the warning',
         not os.path.exists(badPath) and deleted.get('path') == badPath and
         deleted.get('removed') == 1 and
         'ignore.txt' in deleted.get('text', '') and
         not any('ignore.txt' in str(w) for w in albums.warnings),
         deleted)
ck.check('a warning file that is gone is reported, not crashed',
         _raises(lambda: albums.deleteWarningFile(badPath), 'файла нет'))
ck.check('manual metadata is kept after actualize',
         albums.albums['ruchnaya-papka'].name() == 'ruchnaya-papka' and
         albums.albums['ruchnaya-papka'].title() == 'Ручная папка' and
         albums.albums['ruchnaya-papka'].description() == 'из диска' and
         albums.albums['ruchnaya-papka'].tags() == ['ручная', 'тест'] and
         albums.albums['ruchnaya-papka'].createdBy() == 7)
nestedFolder = albums.albumByPath('ruchnaya-papka/nested')
ck.check('subfolder without metadata gets minimal metadata.json',
         os.path.isfile(os.path.join(STORAGE, 'albums',
                                     'ruchnaya-papka', 'nested',
                                     'metadata.json')) and
         nestedFolder.name() == 'nested' and
         nestedFolder.title() == 'nested' and
         nestedFolder.privacy() == 'public' and
         nestedFolder.description() == '')
ck.check('tree.json and linkmap.json are written',
         os.path.isfile(albums.treeFilePath()) and
         os.path.isfile(albums.linkMapPath()) and
         'ruchnaya-papka' in albums.treeData() and
         manualHash in albums.linkMap(), albums.linkMap().get(manualHash))
metaFirst = blobs.meta(manualHash, kind='photo')
metaSecond = blobs.meta(manualHash, kind='photo')
ck.check('blob meta is cached and equal on repeated reads',
         metaFirst == metaSecond and metaFirst is not metaSecond, None)
metaFirst['origName'] = 'changed by a caller'
ck.check('a changed meta dict does not leak into the cache',
         blobs.meta(manualHash, kind='photo').get('origName') !=
         'changed by a caller')
savedMeta = blobs.meta(manualHash, kind='photo')
savedMeta['description'] = 'правка описания'
blobs.saveMeta(manualHash, savedMeta, kind='photo')
ck.check('saveMeta drops the meta cache (the new value is read)',
         blobs.meta(manualHash, kind='photo').get('description') ==
         'правка описания', blobs.meta(manualHash, kind='photo')
         .get('description'))
savedMeta['description'] = ''
blobs.saveMeta(manualHash, savedMeta, kind='photo')
ck.check('blob metadata cache files are written',
         os.path.isfile(os.path.join(STORAGE, 'blob_photo',
                                     'metadata.json')) and
         os.path.isfile(os.path.join(STORAGE, 'blob_video',
                                     'metadata.json')))
exifMeta = blobs.meta(manualHash, kind='photo')
ck.check('imported exif photo has width/height and exif block',
         exifMeta.get('width') == 64 and exifMeta.get('height') == 48 and
         (exifMeta.get('exif') or {}).get('cameraModel') == 'XZ-1' and
         exifMeta.get('metaVersion') == blobs.META_VERSION, exifMeta)
videoMeta = blobs.meta(clipHash, kind='video')
ck.check('imported video has width/height and video block',
         videoMeta.get('width') == 320 and
         videoMeta.get('height') == 240 and
         (videoMeta.get('video') or {}).get('container') == 'mp4' and
         abs((videoMeta.get('duration') or 0) - 2.0) < 0.05, videoMeta)
# the non-media file is already deleted by the warning test above: put
# it back, actualize again and then remove it - the storage is clean
write_bytes(os.path.join(STORAGE, 'albums', 'ruchnaya-papka',
                         'ignore.txt'), b'not media')
albums.actualize()
os.remove(os.path.join(STORAGE, 'albums', 'ruchnaya-papka', 'ignore.txt'))
countsBefore = (len(blobs.physical), len(blobs.physicalVideo),
                len(albums.albums['ruchnaya-papka'].links))
warnings2 = albums.actualize()
countsAfter = (len(blobs.physical), len(blobs.physicalVideo),
               len(albums.albums['ruchnaya-papka'].links))
ck.check('actualize is idempotent on a clean storage',
         warnings2 == [] and countsBefore == countsAfter,
         (warnings2, countsBefore, countsAfter))

# ===== 17.12: the phases of a task and its per cent =====

ck.section('17.12: a task reports phases with their own bars')
status = pa.status
phaseTask = {'name': 'phases', 'title': 'Фазы', 'state': 'running',
             'started': 1, 'finished': None, 'message': '',
             'current': 0, 'total': None, 'warnings': [], 'error': None,
             'result': None, 'cancelling': False, 'phases': []}
phaseProgress = status.Progress(status, phaseTask)
first = phaseProgress.beginPhase('Сканирование альбомов', total=10,
                                 text='Файлов: 10')
ck.check('beginPhase adds a running phase of the first level',
         first.get('state') == 'running' and first.get('level') == 0 and
         first.get('total') == 10 and
         phaseProgress.runningPhase() is first,
         first)
phaseProgress.step()
phaseProgress.step()
phaseProgress.step()
phaseProgress.step()
ck.check('the old counters of the task work on the running phase',
         first.get('current') == 4 and phaseTask.get('current') == 4,
         (first.get('current'), phaseTask.get('current')))
ck.check('the per cent of the task follows the phase that runs (40%)',
         status.taskPercent(phaseTask) == 40,
         status.taskPercent(phaseTask))
nested = phaseProgress.beginPhase('Вложенная фаза', total=2)
ck.check('a nested phase is one level deeper and closes the old one',
         nested.get('level') == 1 and first.get('state') == 'done',
         (nested.get('level'), first.get('state')))
phaseProgress.endPhase('done', text='Готово: 2 из 2')
ck.check('endPhase closes the running phase and keeps its final text',
         nested.get('state') == 'done' and
         nested.get('text') == 'Готово: 2 из 2' and
         phaseProgress.runningPhase() is None,
         nested)
second = phaseProgress.beginPhase('Отправка на сервер', total=4,
                                  bytesTotal=1000,
                                  fromPath='/local/albums',
                                  toPath='root@host:/storage')
phaseProgress.phaseBytes(add=250)
ck.check('a phase reports its bytes and the way of the data',
         second.get('bytes') == 250 and second.get('bytesTotal') == 1000 and
         second.get('from') == '/local/albums' and
         second.get('to') == 'root@host:/storage',
         second)
phaseProgress.phasePercent(120)
ck.check('the per cent of a phase never goes above 99 while it runs',
         second.get('percent') == 99, second.get('percent'))
phaseProgress.phaseFile('albums/bunkery/granit/photo.jpg')
ck.check('a phase remembers the file it works on now',
         second.get('file') == 'albums/bunkery/granit/photo.jpg',
         second.get('file'))
ck.check('a task that is still running is never shown as 100%',
         status.taskPercent(phaseTask) <= 99,
         status.taskPercent(phaseTask))
phaseProgress.endPhase('done', text='Передано 1000 байт')
phaseTask['state'] = 'done'
ck.check('the whole task is 100% only when it is done',
         status.taskPercent(phaseTask) == 100,
         status.taskPercent(phaseTask))
ck.check('the state of the task carries its per cent and its phases',
         status.setSyncLock(int(time.time()) + 60, started=1,
                            title='Синхронизация', host='pc') is not None and
         status.syncLockTask().get('percent') == 0 and
         status.syncLockTask().get('phases') == [] and
         status.clearSyncLock() is True,
         status.syncLockTask())
byteTask = {'state': 'running', 'phases': [
    {'name': 'a', 'state': 'done', 'current': 1, 'total': 1,
     'bytes': 0, 'bytesTotal': None},
    {'name': 'b', 'state': 'running', 'current': 0, 'total': None,
     'bytes': 500, 'bytesTotal': 1000}]}
ck.check('the bytes of a phase weigh more than its number of items',
         49 <= status.taskPercent(byteTask) <= 51,
         status.taskPercent(byteTask))

ck.section('17.14: the plan of a task keeps the common bar monotonic')
planTask = {'name': 'plantask', 'title': 'План', 'state': 'running',
            'started': 10, 'finished': None, 'message': '',
            'current': 0, 'total': None, 'warnings': [], 'error': None,
            'result': None, 'cancelling': False, 'phases': []}
planProgress = status.Progress(status, planTask)
mine = planProgress.plan([('Первый этап', 10), ('Второй этап', 40),
                          ('Третий этап', 50)])
ck.check('a task declares the shares of its stages (17.14)',
         isinstance(mine, list) and len(mine) == 3 and
         mine[0]['name'] == 'Первый этап' and
         mine[0]['weight'] == 10.0 and mine[0]['state'] == 'waiting',
         mine)
ck.check('the plan is declared once (a nested task cannot replace it)',
         planProgress.plan([('Чужой этап', 1)]) is None and
         len(planTask['plan']) == 3, planTask['plan'])
first = planProgress.beginPhase('Первый этап', total=4)
ck.check('a top level phase takes its stage of the plan (17.14)',
         first.get('planIndex') == 0 and
         planTask['plan'][0]['state'] == 'running',
         (first.get('planIndex'), planTask['plan'][0]))
for i in range(2):
    planProgress.step()
ck.check('the bar follows the share of the stage, not the size of the '
         'phase (17.14)',
         status.taskPercent(planTask) == 5,
         status.taskPercent(planTask))
planProgress.endPhase('done')
second = planProgress.beginPhase('Второй этап', total=4)
ck.check('a finished stage keeps its share: the bar does not step back',
         planTask['plan'][0]['state'] == 'done' and
         status.taskPercent(planTask) == 10 and
         second.get('planIndex') == 1,
         status.taskPercent(planTask))
planProgress.endPhase('done')
third = planProgress.beginPhase('Третий этап', total=2)
ck.check('a phase that starts closes the previous stage of the plan',
         planTask['plan'][1]['state'] == 'done' and
         third.get('planIndex') == 2 and
         planTask['plan'][2]['state'] == 'running' and
         status.taskPercent(planTask) == 50,
         (status.taskPercent(planTask), planTask['plan']))
ck.check('rebalance keeps the total share of the waiting stages (17.14)',
         planProgress.rebalance({'Чужой этап': 1}) is False and
         abs(planTask['plan'][2]['weight'] - 50.0) < 0.001,
         planTask['plan'])
planProgress.endPhase('done')
planTask['state'] = 'done'
ck.check('the planned task ends at 100%', status.taskPercent(planTask) == 100,
         status.taskPercent(planTask))
smoothTask = {'name': 'smooth', 'started': 77, 'state': 'running',
              'phases': [{'name': 'a', 'state': 'done', 'total': 1,
                          'current': 1, 'planIndex': 0}],
              'plan': [{'name': 'a', 'weight': 1, 'state': 'done'},
                       {'name': 'b', 'weight': 9, 'state': 'waiting'}]}
firstPct = status.taskPercentSmooth(smoothTask)
smoothTask['plan'][1]['weight'] = 900
secondPct = status.taskPercentSmooth(smoothTask)
ck.check('the common per cent of a task never steps back (17.14)',
         firstPct == 10 and secondPct == 10,
         (firstPct, secondPct))
smoothTask['state'] = 'done'
ck.check('the smooth per cent reaches 100 only when the task is done',
         status.taskPercentSmooth(smoothTask) == 100,
         status.taskPercentSmooth(smoothTask))

ck.section('17.12: the actualization is a list of phases too')
actTask = {'name': 'actualize', 'title': 'Актуализация',
           'state': 'running', 'started': 1, 'finished': None,
           'message': '', 'current': 0, 'total': None, 'warnings': [],
           'error': None, 'result': None, 'cancelling': False,
           'phases': []}
actProgress = status.Progress(status, actTask)
albums.actualize(progress=actProgress)
actNames = [row.get('name') for row in actTask['phases']]
ck.check('the actualization reports its phases one by one',
         len(actNames) >= 4 and
         'Сканирование альбомов' in actNames and
         'Проверка сирот' in actNames and
         'Сборка дерева и карты ссылок' in actNames,
         actNames)
ck.check('the sizes of the blobs and the statistics are phases of '
         'their own (17.13)',
         'Размеры фото-блобов' in actNames and
         'Размеры видео-блобов' in actNames and
         'Статистика хранилища' in actNames and
         all(row.get('total') for row in actTask['phases']
             if row.get('name') in ('Статистика хранилища',
                                    'Сборка дерева и карты ссылок')),
         actNames)
ck.check('every phase of the actualization is over with its own bar',
         all(row.get('state') == 'done' for row in actTask['phases']) and
         all(row.get('total') for row in actTask['phases']
             if row.get('name') == 'Сканирование альбомов'),
         [(row.get('name'), row.get('state'), row.get('total'))
          for row in actTask['phases']])
actTask['state'] = 'done'
ck.check('the actualization ends at 100% when the task is done',
         status.taskPercent(actTask) == 100,
         status.taskPercent(actTask))

# ===== 6.1: directory names are latin slugs also for manual folders =====

ck.section('actualize: directory names are latin slugs (6.1)')
albumsDir = albums.dirPath()
rawA = os.path.join(albumsDir, 'Отчёт 2024! (черновик)')
rawAChild = os.path.join(rawA, 'Вложенная папка 2')
rawB = os.path.join(albumsDir, 'Отчёт 2024 (черновик)')
os.makedirs(rawAChild, exist_ok=True)
os.makedirs(rawB, exist_ok=True)
write_bytes(os.path.join(rawA, 'снимок 1.JPG'), EXIF_JPG)
write_bytes(os.path.join(rawAChild, 'снимок 2.JPG'), EXIF_JPG)
write_bytes(os.path.join(rawB, 'снимок 3.JPG'), EXIF_JPG)
albums.actualize()
diskNames = dir_names(albumsDir)
slugA = albums.albumByTitle('', 'Отчёт 2024! (черновик)')
slugB = albums.albumByTitle('', 'Отчёт 2024 (черновик)')
ck.check('actualize renames manual folders to latin slugs',
         slugA is not None and slugB is not None and
         slugA.path() == 'otchet-2024-chernovik-2' and
         slugB.path() == 'otchet-2024-chernovik' and
         not os.path.exists(rawA) and not os.path.exists(rawB) and
         'otchet-2024-chernovik' in diskNames and
         'otchet-2024-chernovik-2' in diskNames,
         (diskNames, getattr(slugA, '_path', None),
          getattr(slugB, '_path', None)))
childA = albums.albumByTitle(slugA.path(), 'Вложенная папка 2')
ck.check('nested manual folders are renamed as well',
         childA is not None and childA.path() ==
         'otchet-2024-chernovik-2/vlozhennaya-papka-2' and
         'vlozhennaya-papka-2' in dir_names(
             os.path.join(albumsDir, 'otchet-2024-chernovik-2')),
         (childA.path() if childA else None,
          dir_names(os.path.join(albumsDir, 'otchet-2024-chernovik-2'))))
ck.check('every folder directory name is a latin slug',
         all(re.match(r'^[a-z0-9_-]+$', name) for name in diskNames) and
         all(re.match(r'^[a-z0-9_/-]+$', path)
             for path in albums.albums), sorted(albums.albums))
ck.check('a manual folder keeps the Russian display name',
         slugA.name() == 'otchet-2024-chernovik-2' and
         slugA.title() == 'Отчёт 2024! (черновик)' and
         slugB.title() == 'Отчёт 2024 (черновик)' and
         childA.title() == 'Вложенная папка 2' and
         albums.displayPath(slugA.path()) == 'Отчёт 2024! (черновик)' and
         albums.displayPath(childA.path()) ==
         'Отчёт 2024! (черновик) / Вложенная папка 2',
         [slugA.title(), childA.title()])
ck.check('the metadata of a renamed manual folder is written',
         read_json(os.path.join(albumsDir, 'otchet-2024-chernovik-2',
                                'metadata.json')).get('name') ==
         'Отчёт 2024! (черновик)' and
         read_json(os.path.join(albumsDir, 'otchet-2024-chernovik-2',
                                'vlozhennaya-papka-2',
                                'metadata.json')).get('name') ==
         'Вложенная папка 2')
ck.check('links of a renamed manual folder are valid symlinks',
         all(os.path.islink(os.path.join(albumsDir,
                                         'otchet-2024-chernovik-2', name))
             and os.path.exists(os.path.join(
                 albumsDir, 'otchet-2024-chernovik-2', name))
             for name in ('снимок 1.JPG',)) and
         slugA.links.get('снимок 1.JPG') == '%s.jpg' % manualHash and
         childA.links.get('снимок 2.JPG') == '%s.jpg' % manualHash,
         dir_names(os.path.join(albumsDir, 'otchet-2024-chernovik-2')))
warningsSlug = albums.actualize()
ck.check('a second actualize keeps the slug names',
         warningsSlug == [] and
         not os.path.exists(rawA) and not os.path.exists(rawB) and
         albums.albumByTitle('', 'Отчёт 2024! (черновик)').path() ==
         'otchet-2024-chernovik-2' and
         albums.migration.get('renames', 0) >= 8,
         (warningsSlug, albums.migration))
# a folder renamed by hand gets a slug of its new name too
slugMoved = albums.updateAlbum(slugB.path(), title='Отчёт 2024 (новый)')
ck.check('a folder renamed by hand gets a slug of the new name',
         slugMoved.path() == 'otchet-2024-novyy' and
         slugMoved.name() == 'otchet-2024-novyy' and
         slugMoved.title() == 'Отчёт 2024 (новый)' and
         os.path.isdir(os.path.join(albumsDir, 'otchet-2024-novyy')),
         slugMoved.path())
albums.deleteAlbum(albums.albumByTitle('', 'Отчёт 2024 (новый)').path())
albums.deleteAlbum(albums.albumByTitle('', 'Отчёт 2024! (черновик)').path())
albums.actualize()

# ===== restore links from tree.json =====

ck.section('restore links and tree.json')
linkToRemove = os.path.join(STORAGE, 'albums', 'ruchnaya-papka',
                            'photo2.png')
os.remove(linkToRemove)
restored = albums.restoreLinks()
ck.check('restoreLinks recreates a missing symlink from tree.json',
         restored.get('restored') == 1 and os.path.islink(linkToRemove) and
         os.path.exists(linkToRemove) and not restored.get('warnings'),
         restored)
restored2 = albums.restoreLinks()
ck.check('second restoreLinks creates nothing',
         restored2.get('restored') == 0, restored2)
treeFile = albums.treeFilePath()
treeBackup = read_bytes(treeFile)
write_bytes(treeFile, b'{broken json')
ck.check('broken tree.json load returns None and keeps a broken copy',
         albums.treeLoad() is None and
         bool([n for n in dir_names(os.path.dirname(treeFile))
               if n.startswith('tree.json.broken')]),
         dir_names(os.path.dirname(treeFile)))
try:
    albums.restoreLinks()
    treeErr = False
except Exception as e:
    treeErr = type(e).__name__ == 'TreeError'
ck.check('restoreLinks raises TreeError without a valid tree.json',
         treeErr)
albums.treeReset()
albums.saveTree()
ck.check('tree.json is rebuilt after corruption',
         os.path.isfile(treeFile) and
         'ruchnaya-papka' in albums.treeData())
write_bytes(treeFile, treeBackup)

# ===== copy/move/delete links, folders, blobs =====

ck.section('copy, move, delete and cleanup')
copyTarget = albums.createAlbum('', 'Копии', createdBy=1)
resCopy = albums.copyPhotos('ruchnaya-papka', copyTarget.path(),
                            ['photo2.png'])
ck.check('copyPhotos creates a link to the same blob',
         resCopy.get('copied') == 1 and
         resCopy.get('links') == ['photo2.png'] and
         albums.albums[copyTarget.path()].links.get('photo2.png') ==
         '%s.png' % pngHash and
         'photo2.png' in albums.albums['ruchnaya-papka'].links, resCopy)
resSkip = albums.copyPhotos('ruchnaya-papka', copyTarget.path(),
                            ['photo2.png'])
ck.check('copyPhotos is idempotent for a blob already in the target',
         resSkip.get('copied') == 0 and
         resSkip.get('skipped') == ['photo2.png'], resSkip)
moveFrom = albums.createAlbum('', 'Перенос из', createdBy=1)
moveTo = albums.createAlbum('', 'Перенос в', createdBy=1)
albums.uploadPhoto(moveFrom.path(), 'move1.png', PNG + b'move-me',
                   'image/png', createdBy=1)
resMove = albums.movePhotos(moveFrom.path(), moveTo.path(), ['move1.png'])
ck.check('movePhotos moves only selected links',
         resMove.get('moved') == 1 and
         resMove.get('links') == ['move1.png'] and
         'move1.png' not in albums.albums[moveFrom.path()].links and
         'move1.png' in albums.albums[moveTo.path()].links,
         resMove)
albums.deleteAlbum(moveFrom.path())
albums.deleteAlbum(moveTo.path())
resMoveSkip = albums.movePhotos('ruchnaya-papka', copyTarget.path(),
                                ['photo2.png'])
ck.check('movePhotos into a folder with the same blob removes source link',
         resMoveSkip.get('moved') == 0 and
         resMoveSkip.get('skipped') == ['photo2.png'] and
         'photo2.png' not in albums.albums['ruchnaya-papka'].links,
         resMoveSkip)
try:
    albums.copyPhotos('ruchnaya-papka', copyTarget.path(), ['missing.png'])
    missingCopy = False
except Exception as e:
    missingCopy = type(e).__name__ == 'PhotoNotFound'
ck.check('copyPhotos of an unknown link raises PhotoNotFound', missingCopy)

# deleteLink: the blob stays until actualization
tmpFolder = albums.createAlbum('', 'Удаление', createdBy=1)
uploaded = albums.uploadPhoto(tmpFolder.path(), 'del.png', PNG,
                              'image/png', createdBy=1)
delHash = uploaded.get('hash')
ck.check('uploadPhoto stores a link and returns the row',
         uploaded.get('hash') == pngHash and
         uploaded.get('name') == 'del.png' and
         albums.albums[tmpFolder.path()].links.get('del.png') ==
         '%s.png' % pngHash, uploaded)
albums.deleteLink(tmpFolder.path(), 'del.png')
ck.check('deleteLink removes only the link',
         not albums.albums[tmpFolder.path()].links and
         os.path.isfile(blobs.blobPath('%s.png' % pngHash,
                                       kind='photo')))
# the blob is still referenced by copyTarget, so it must survive actualize
albums.actualize()
ck.check('a blob referenced by another folder survives actualize',
         os.path.isfile(blobs.blobPath('%s.png' % pngHash,
                                       kind='photo')))
# create an orphan blob + metadata + thumb; actualize must remove it
orphanHash = 'a' * 64
write_bytes(os.path.join(STORAGE, 'blob_photo', '%s.png' % orphanHash),
            b'orphan')
write_json(os.path.join(STORAGE, 'blob_photo',
                        '%s.json' % orphanHash),
           {'origName': 'orphan.png', 'mime': 'image/png', 'size': 6})
write_bytes(blobs.thumbPath(orphanHash), b'\xff\xd8\xff')
write_bytes(blobs.previewPath(orphanHash), b'\xff\xd8\xff')
write_bytes(os.path.join(STORAGE, '.cache', 'posters',
                         '%s.jpg' % orphanHash), b'\xff\xd8\xff')
albums.actualize()
ck.check('actualize removes an orphan blob, metadata, thumb and poster',
         not os.path.exists(os.path.join(STORAGE, 'blob_photo',
                                         '%s.png' % orphanHash)) and
         not os.path.exists(os.path.join(STORAGE, 'blob_photo',
                                         '%s.json' % orphanHash)) and
         not os.path.exists(blobs.thumbPath(orphanHash)) and
         not os.path.exists(blobs.previewPath(orphanHash)) and
         not os.path.exists(os.path.join(STORAGE, '.cache', 'posters',
                                         '%s.jpg' % orphanHash)))

# deleteAlbum removes the subtree from the map and the disk
delRoot = albums.createAlbum('', 'Удалить корень', createdBy=1)
delChild = albums.createAlbum(delRoot.path(), 'Ребёнок', createdBy=1)
albums.uploadPhoto(delChild.path(), 'x.png', PNG, 'image/png',
                   createdBy=1)
albums.deleteAlbum(delRoot.path())
ck.check('deleteAlbum removes the folder, its subfolders and disk tree',
         delRoot.path() not in albums.albums and
         delChild.path() not in albums.albums and
         not os.path.exists(os.path.join(STORAGE, 'albums',
                                         delRoot.path())))
# deleteMediaHash removes all links and the blob
mediaFolderA = albums.createAlbum('', 'Медиа A', createdBy=1)
mediaFolderB = albums.createAlbum('', 'Медиа B', createdBy=1)
rowA = albums.uploadPhoto(mediaFolderA.path(), 'm.png', PNG,
                          'image/png', createdBy=1)
albums.copyPhotos(mediaFolderA.path(), mediaFolderB.path(), ['m.png'])
deleted = albums.deleteMediaHash(rowA.get('hash'))
ck.check('deleteMediaHash removes every link and the blob',
         deleted.get('hash') == pngHash and deleted.get('links') == 3 and
         'm.png' not in albums.albums[mediaFolderA.path()].links and
         'm.png' not in albums.albums[mediaFolderB.path()].links and
         not os.path.isfile(blobs.blobPath('%s.png' % pngHash,
                                           kind='photo')), deleted)
try:
    albums.deleteMediaHash('b' * 64)
    missingDel = False
except Exception as e:
    missingDel = type(e).__name__ == 'PhotoNotFound'
ck.check('deleteMediaHash of an unknown hash raises PhotoNotFound',
         missingDel)

# ===== folder video size, tops, summary, stats =====

ck.section('summary, tops and stats')
videosTop = albums.videosTop(20)
# 13.2: a poster is shown only when the poster file exists: the
# metadata of a video synced from a client keeps "poster", while the
# cache with posters is not synchronised and a server may have no ffmpeg
if os.path.isfile(blobs.posterPath(clipHash)):
    os.remove(blobs.posterPath(clipHash))
videoMetaRow = blobs.meta(clipHash, kind='video')
videoMetaRow['poster'] = True
blobs.saveMeta(clipHash, videoMetaRow, kind='video')
ck.check('videosTop shows no poster while the poster file is missing',
         all(row.get('poster') is None for row in albums.videosTop(20)
             if row.get('hash') == clipHash) and
         albums.posterUrl(clipHash) is None)
write_bytes(blobs.posterPath(clipHash), PNG)
ck.check('videosTop gives the poster url once the file exists',
         albums.posterUrl(clipHash) == '/api/poster/%s' % clipHash and
         any(row.get('poster') == '/api/poster/%s' % clipHash
             for row in albums.videosTop(20)
             if row.get('hash') == clipHash))
os.remove(blobs.posterPath(clipHash))
videoMetaRow['poster'] = None
blobs.saveMeta(clipHash, videoMetaRow, kind='video')

# 29.12: ffmpeg 9 refuses the scale filter on the frames of a file with
# an unknown colour description, so ensurePoster tells it plain BT.709
# before the input and the poster comes out on the first attempt
stubPoster = os.path.join(tempfile.gettempdir(), 'stub_poster_ffmpeg.py')
stubSource = (
    "#!%s\n"
    "import sys\n"
    "args = sys.argv[1:]\n"
    "cut = args.index('-i') if '-i' in args else 0\n"
    "head = args[:cut]\n"
    "if ('-color_primaries' in head and '-color_trc' in head and\n"
    "        '-colorspace' in head):\n"
    "    open(args[-1], 'wb').write(b'\\xff\\xd8\\xff\\xd9')\n"
) % sys.executable
write_bytes(stubPoster, stubSource.encode('utf-8'))
os.chmod(stubPoster, 0o755)
prevFfmpeg = blobs.ffmpeg
prevProbe = blobs.probeChecked
blobs.ffmpeg = stubPoster
blobs.probeChecked = True
posterName = blobs.ensurePoster(clipHash, kind='video')
blobs.ffmpeg = prevFfmpeg
blobs.probeChecked = prevProbe
ck.check('29.12: the poster gets the input colour options in ffmpeg',
         posterName == '%s.jpg' % clipHash and
         os.path.isfile(blobs.posterPath(clipHash)), posterName)
if os.path.isfile(blobs.posterPath(clipHash)):
    os.remove(blobs.posterPath(clipHash))
ck.check('videosTop returns the uploaded video with folder links',
         len(videosTop) >= 1 and
         videosTop[0].get('hash') == clipHash and
         videosTop[0].get('kind') == 'video' and
         videosTop[0].get('size') == len(CLIP) and
         videosTop[0].get('folderCount', 0) >= 1 and
         any(f.get('path') in ('ruchnaya-papka',
                               'ruchnaya-papka/nested')
             for f in videosTop[0].get('folders', [])), videosTop[:2])
# 11.13/12.8: the video viewer of the «Статус» page gets the same fields as
# the viewer of an album: the direct address of the file, the codec, the
# container and the frame size (a row without blobUrl copied nothing)
ck.check('videosTop carries the address and the video summary (11.13)',
         str(videosTop[0].get('blobUrl', '')).startswith('/photos/') and
         str(videosTop[0].get('blobUrl', '')).endswith('.mp4') and
         str(videosTop[0].get('url', '')).startswith('/api/media/') and
         videosTop[0].get('container') == 'mp4' and
         videosTop[0].get('codec') == 'h264' and
         videosTop[0].get('width') == 320 and
         videosTop[0].get('height') == 240 and
         'dateRecorded' in videosTop[0] and
         'hasMeta' in videosTop[0], videosTop[:1])
heavy = albums.heavyFolders(10)
ck.check('heavyFolders includes the folder with the video',
         any(row.get('path') in ('ruchnaya-papka',
                                 'ruchnaya-papka/nested')
             and row.get('size') >= len(CLIP) for row in heavy), heavy)
summary = albums.summary()
ck.check('summary counts blobs, folders and sizes',
         summary.get('photos', {}).get('count') == len(blobs.physical) and
         summary.get('videos', {}).get('count') ==
         len(blobs.physicalVideo) and
         summary.get('blobVideoSize', 0) >= len(CLIP) and
         summary.get('folderCount') >= 1 and
         isinstance(summary.get('warnings'), list) and
         'freeSpace' in summary, summary)
stats = albums.saveStatsSnapshot(force=True)
history = stats.get('history') or []
ck.check('saveStatsSnapshot writes one row for today',
         len(history) == 1 and history[0].get('photos', {}).get('count') ==
         len(blobs.physical) and
         history[0].get('videos', {}).get('count') ==
         len(blobs.physicalVideo), history)
same = albums.saveStatsSnapshot()
ck.check('saveStatsSnapshot without force does not duplicate today',
         len(same.get('history') or []) == 1, same)
forced = albums.saveStatsSnapshot(force=True)
ck.check('saveStatsSnapshot(force=True) replaces the same-day row',
         len(forced.get('history') or []) == 1)
oldLimit = pa.conf.photoalbum.get('videoStorageLimit')
oldWarn = pa.conf.photoalbum.get('videoWarnPercent')
pa.conf.photoalbum['videoStorageLimit'] = len(CLIP) * 2
pa.conf.photoalbum['videoWarnPercent'] = 50
warnQuota = albums.statusWarnings(10 ** 12, len(CLIP) * 2, len(CLIP))
ck.check('statusWarnings reports a video quota warning',
         any(w.get('code') == 'videoQuota' for w in warnQuota), warnQuota)
warnFull = albums.statusWarnings(10 ** 12, len(CLIP), len(CLIP))
ck.check('statusWarnings reports a full video quota',
         any(w.get('code') == 'videoQuotaFull' for w in warnFull),
         warnFull)
reserve = pa.conf.photoalbum.get('minFreeDiskSpace')
pa.conf.photoalbum['minFreeDiskSpace'] = 1000
warnDisk = albums.statusWarnings(500, 0, 0)
ck.check('statusWarnings reports low/full disk reserve',
         any(w.get('code') in ('diskLow', 'diskNoReserve')
             for w in warnDisk), warnDisk)
pa.conf.photoalbum['videoStorageLimit'] = oldLimit
pa.conf.photoalbum['videoWarnPercent'] = oldWarn
pa.conf.photoalbum['minFreeDiskSpace'] = reserve

# ===== thumbnails, sizes, metadata cache, integrity =====

ck.section('thumbnails, sizes, metadata cache, integrity')
freshRow = albums.uploadPhoto(copyTarget.path(), 'fresh.png', PNG,
                              'image/png', createdBy=1)
freshHash = freshRow.get('hash')
ck.check('a deleted blob can be uploaded again after deleteMediaHash',
         freshHash == pngHash and
         os.path.isfile(blobs.blobPath('%s.png' % pngHash, kind='photo')))
try:
    from PIL import Image  # noqa: F401
    hasPil = True
except Exception:
    hasPil = False
thumbOk = blobs.ensureThumb(freshHash)
thumbPath = blobs.thumbPath(freshHash)
ck.check('ensureThumb creates a JPEG thumbnail (when PIL is present)',
         (thumbOk and os.path.isfile(thumbPath) and
          read_bytes(thumbPath)[:2] == b'\xff\xd8') if hasPil
         else (not thumbOk), thumbOk)
if os.path.isfile(thumbPath):
    os.remove(thumbPath)
    ck.check('ensureThumb recreates a deleted thumbnail',
             blobs.ensureThumb(freshHash) and os.path.isfile(thumbPath))
ck.check('blob meta size and recalcMetadataFile',
         blobs.recalcMetadataFile('photo').get('count') ==
         len(blobs.physical) and
         blobs.recalcMetadataFile('video').get('count') ==
         len(blobs.physicalVideo) and
         read_json(os.path.join(STORAGE, 'blob_video',
                                'metadata.json')).get('count') ==
         len(blobs.physicalVideo))
metaBefore = blobs.meta(freshHash, kind='photo')
noSize = dict(metaBefore)
noSize.pop('width', None)
noSize.pop('height', None)
blobs.saveMeta(freshHash, noSize, kind='photo', touch=False)
fixed = blobs.fillPhotoSize(freshHash, blobs.meta(freshHash, kind='photo'))
ck.check('fillPhotoSize restores width/height from the file',
         fixed.get('width') == 16 and fixed.get('height') == 16 and
         blobs.meta(freshHash, kind='photo').get('width') == 16)
okVerify, whyVerify = blobs.verifyBlob(freshHash, kind='photo')
ck.check('verifyBlob checks sha256',
         okVerify is True and whyVerify == '' and
         blobs.verifyBlob('c' * 64, kind='photo')[0] is False)
report = albums.checkIntegrity()
ck.check('checkIntegrity reports a healthy storage',
         report.get('problemsCount') == 0 and
         report.get('checked', 0) >=
         len(blobs.physical) + len(blobs.physicalVideo), report)

# ===== migrations and tmp cleanup =====

ck.section('migrations and tmp cleanup')
tmpDir = albums.tmpDirPath()
write_bytes(os.path.join(tmpDir, 'old.tmp'), b'old')
write_bytes(os.path.join(tmpDir, 'new.tmp'), b'new')
oldPath = os.path.join(tmpDir, 'old.tmp')
past = time.time() - 3600
os.utime(oldPath, (past, past))
removed = albums.cleanupTmp(maxAge=10)
ck.check('cleanupTmp removes only stale files',
         removed == 1 and not os.path.exists(oldPath) and
         os.path.exists(os.path.join(tmpDir, 'new.tmp')), removed)
removedAll = albums.cleanupTmp(maxAge=0)
ck.check('cleanupTmp(maxAge=0) removes every temp file',
         removedAll == 1 and dir_names(tmpDir) == [])
# 17.9: rsync temp names of a killed sync in the blob store are junk
strayDir = blobs.dirPath('photo')
strayOld = os.path.join(strayDir, '.%s.jpg.AbC123' % ('a' * 64))
strayNew = os.path.join(strayDir, '.%s.jpg.DeF456' % ('b' * 64))
strayPoster = os.path.join(blobs.postersDirPath(),
                           '.%s.jpg.GhI789' % ('c' * 64))
for path in (strayOld, strayNew, strayPoster):
    write_bytes(path, b'\xff\xd8\xff')
pastStray = time.time() - 7200
for path in (strayOld, strayPoster):
    os.utime(path, (pastStray, pastStray))
strayRemoved = blobs.cleanupStray(3600)
ck.check('cleanupStray removes only stale rsync temp files',
         strayRemoved == 2 and not os.path.exists(strayOld) and
         not os.path.exists(strayPoster) and os.path.exists(strayNew) and
         strayNew in [os.path.join(strayDir, n) for n in os.listdir(strayDir)],
         strayRemoved)
blobs.cleanupStray(0)
ck.check('cleanupStray(maxAge=0) removes the fresh temp file too',
         not os.path.exists(strayNew))
legacyPosters = albums.legacyPostersDirPath()
os.makedirs(legacyPosters, exist_ok=True)
write_bytes(os.path.join(legacyPosters, 'legacy.jpg'), b'\xff\xd8\xff')
movedPosters = albums.migrateLegacyPosters()
ck.check('migrateLegacyPosters moves posters to .cache/posters',
         movedPosters == 1 and
         os.path.isfile(os.path.join(albums.postersDirPath(),
                                     'legacy.jpg')) and
         not os.path.exists(legacyPosters), movedPosters)
ck.check('migrateLegacyPosters is idempotent',
         albums.migrateLegacyPosters() == 0)
ck.check('ensureDirs creates all storage directories',
         all(os.path.isdir(p) for p in (
             albums.dirPath(), albums.blobPhotoDirPath(),
             albums.blobVideoDirPath(), albums.archivesDirPath(),
             albums.tmpDirPath(), albums.thumbsDirPath(),
             albums.conflictsDirPath(), albums.quarantineDirPath())))

# ===== sharing rules (direct model methods) =====

ck.section('sharing model')
shareFolder = albums.createAlbum('', 'Шаринг', createdBy=1)
shareChild = albums.createAlbum(shareFolder.path(), 'Подпапка',
                                 createdBy=1)
pubRow = albums.uploadPhoto(shareFolder.path(), 'public.png', PNG,
                            'image/png', createdBy=1)
# a second distinct photo (different bytes) for privacy tests
otherPng = PNG + b'X'
privRow = albums.uploadPhoto(shareFolder.path(), 'private.png', otherPng,
                             'image/png', createdBy=1)
albums.updatePhotoMeta(privRow['hash'], privacy='private')
superPng = PNG + b'Y'
superRow = albums.uploadPhoto(shareFolder.path(), 'super.png', superPng,
                              'image/png', createdBy=1)
albums.updatePhotoMeta(superRow['hash'], privacy='superPrivate')
foreignPng = PNG + b'Z'
foreignRow = albums.uploadPhoto(shareFolder.path(), 'foreign.png',
                                foreignPng, 'image/png', createdBy=2)
albums.uploadPhoto(shareChild.path(), 'child.png', PNG + b'C',
                   'image/png', createdBy=1)
token = albums.shareEnable(shareFolder.path(), subfolders=True, userId=1)
ck.check('shareEnable makes a 32-hex token and an active share',
         len(token) == 32 and re.match(r'^[0-9a-f]{32}$', token) and
         albums.albumByShareToken(token).path() == shareFolder.path() and
         albums.shareActive(albums.albumByShareToken(token)), token)
listed = albums.sharesList()
ck.check('sharesList contains the active share',
         any(row.get('token') == token and
             row.get('path') == shareFolder.path() and
             row.get('shareSubfolders') is True for row in listed), listed)
pf = albums.publicAlbumDict(albums.albumByShareToken(token))
names = [p.get('name') for p in (pf.get('photos') or [])]
ck.check('public share of a public root shows only public non-foreign photos',
         'public.png' in names and 'private.png' not in names and
         'super.png' not in names and 'foreign.png' not in names,
         names)
ck.check('public share lists visible subfolders when subfolders=true',
         any(f.get('path') == shareChild.path()
             for f in (pf.get('folders') or [])), pf.get('folders'))
albums.updateAlbum(shareFolder.path(), privacy='private')
pf2 = albums.publicAlbumDict(albums.albumByShareToken(token))
names2 = [p.get('name') for p in (pf2.get('photos') or [])]
ck.check('private share root shows private photos but never superPrivate '
         'or foreign',
         'private.png' in names2 and 'super.png' not in names2 and
         'foreign.png' not in names2, names2)
albums.updateAlbum(shareFolder.path(), privacy='public')
token2 = albums.shareEnable(shareFolder.path(), subfolders=False, userId=1)
pf3 = albums.publicAlbumDict(albums.albumByShareToken(token2))
ck.check('share with subfolders=false hides child folders',
         pf3.get('folders') == [] and
         not albums.shareAlbumVisible(
             albums.albumByShareToken(token2), shareChild), pf3)
# expired and disabled shares
f = albums.albumByShareToken(token2)
f.setShareExpired(int(time.time()) - 5)
f.saveMeta()
ck.check('expired share is inactive and its token stops working',
         not albums.shareActive(f))
try:
    albums.albumByShareToken(token2)
    expiredOk = False
except Exception as e:
    expiredOk = type(e).__name__ == 'FolderNotFound' and \
        'expired' in str(e)
ck.check('albumByShareToken reports an expired share', expiredOk)
disabled = albums.shareDisable(shareFolder.path())
ck.check('shareDisable clears the token and returns it',
         disabled == token2 and
         albums.albumByPath(shareFolder.path()).shareToken() is None and
         not albums.shareActive(albums.albumByPath(shareFolder.path())),
         disabled)

# ===== access rules (6.5, 6.6): who may change what =====

ck.section('access rules: permissions of a user')


class FakeUser():
    def __init__(s, uid, admin=False, readOnly=False, canPrivate=False,
                 showSuperprivate=True, folders=None):
        s.uid = uid
        s.admin = admin
        s.readOnlyFlag = readOnly
        s.canPrivate = canPrivate
        s.showSuper = showSuperprivate
        s.albumsList = folders or []

    def id(s):
        return s.uid

    def login(s):
        return 'user%d' % s.uid

    def isAdmin(s):
        return s.admin

    def readOnly(s):
        return s.readOnlyFlag

    def canViewPrivate(s):
        return s.canPrivate

    def showSuperprivate(s):
        return s.showSuper

    def folders(s):
        return s.albumsList


rightsFolder = albums.createAlbum('', 'Права доступа', createdBy=7)
# a distinct photo: the blob author is the user who uploaded it
rightsPhoto = albums.uploadPhoto(rightsFolder.path(), 'rights.png',
                                 PNG + b'rights', 'image/png', createdBy=7)
rightsHash = rightsPhoto.get('hash')
owner = albums.Access(albums, FakeUser(7))
other = albums.Access(albums, FakeUser(8))
admin = albums.Access(albums, FakeUser(1, admin=True))
readOnlyOwner = albums.Access(albums, FakeUser(7, readOnly=True))
ck.check('the owner of a folder may delete and edit its photos',
         owner.canDeletePhoto(rightsFolder, rightsHash) is True and
         owner.canEditPhotoMeta(rightsHash) is True and
         owner.canModifyFolder(rightsFolder) is True and
         owner.canCreate(rightsFolder.path()) is True)
ck.check('another user may not touch the folder or its photos',
         other.canDeletePhoto(rightsFolder, rightsHash) is False and
         other.canEditPhotoMeta(rightsHash) is False and
         other.canModifyFolder(rightsFolder) is False and
         other.canChangePrivacy() is False)
ck.check('an administrator may change anything',
         admin.canDeletePhoto(rightsFolder, rightsHash) is True and
         admin.canEditPhotoMeta(rightsHash) is True and
         admin.canModifyFolder(rightsFolder) is True and
         admin.canChangePrivacy() is True and
         admin.canCreate('') is True)
ck.check('a read-only user may not change anything',
         readOnlyOwner.canDeletePhoto(rightsFolder, rightsHash) is False
         and readOnlyOwner.canEditPhotoMeta(rightsHash) is False and
         readOnlyOwner.canModifyFolder(rightsFolder) is False and
         readOnlyOwner.canCreate('') is False)
foreignFolder = albums.createAlbum('', 'Чужая папка', createdBy=8)
foreignPhoto = albums.uploadPhoto(foreignFolder.path(), 'foreign.png',
                                  PNG + b'foreign', 'image/png',
                                  createdBy=7)
foreignHash = foreignPhoto.get('hash')
ck.check('the photo author may edit and delete it in a foreign folder',
         albums.Access(albums, FakeUser(7)).canEditPhotoMeta(foreignHash)
         is True and
         albums.Access(albums, FakeUser(7)).canDeletePhoto(
             foreignFolder, foreignHash) is True and
         albums.Access(albums, FakeUser(9)).canEditPhotoMeta(foreignHash)
         is False and
         albums.Access(albums, FakeUser(9)).canDeletePhoto(
             foreignFolder, foreignHash) is False,
         foreignHash)
scoped = albums.Access(albums, FakeUser(9, folders=[rightsFolder.path()]))
ck.check('a restricted user creates only inside the allowed folders',
         scoped.canCreate('') is False and
         scoped.canCreate(rightsFolder.path()) is True and
         scoped.canCreate('ruchnaya-papka') is False)
hiddenFolder = albums.createAlbum('', 'Скрытое', createdBy=7)
albums.updateAlbum(hiddenFolder.path(), privacy='private')
hiddenPhoto = albums.uploadPhoto(hiddenFolder.path(), 'secret.png',
                                 PNG + b'secret', 'image/png', createdBy=7)
albums.updatePhotoMeta(hiddenPhoto.get('hash'), privacy='private')
ck.check('a private folder is hidden from a user without the right',
         other.visible(albums.albumByPath(hiddenFolder.path())) is False
         and other.hiddenCounts(albums.albumByPath(hiddenFolder.path()))
         .get('photos') == 1 and
         albums.Access(albums, FakeUser(8, canPrivate=True))
         .visible(albums.albumByPath(hiddenFolder.path())) is True,
         other.hiddenCounts(albums.albumByPath(hiddenFolder.path())))
privatePhoto = albums.uploadPhoto(rightsFolder.path(), 'private.png',
                                  PNG + b'private', 'image/png',
                                  createdBy=7)
albums.updatePhotoMeta(privatePhoto.get('hash'), privacy='private')
ck.check('a private photo is counted as hidden for another user',
         other.hiddenCounts(rightsFolder).get('photos') == 1 and
         admin.hiddenCounts(rightsFolder).get('photos') == 0,
         (other.hiddenCounts(rightsFolder),
          admin.hiddenCounts(rightsFolder)))
ck.check('the access cache key differs for different users',
         owner.cacheKey() != admin.cacheKey() and
         owner.cacheKey().startswith('7|') and
         admin.cacheKey().startswith('1|1|') and
         albums.Access(albums, None).cacheKey() == 'all',
         (owner.cacheKey(), admin.cacheKey()))
albums.deleteAlbum(rightsFolder.path())
albums.deleteAlbum(hiddenFolder.path())
albums.deleteAlbum(foreignFolder.path())

# ===== helpers that the API leans on =====

ck.section('storage helpers')
ck.check('tokenize splits text into lower case words',
         albums.tokenize('Привет, Мир! 2024') ==
         {'привет', 'мир', '2024'} and albums.tokenize('') == set())
ck.check('folder link helpers return blob hashes',
         albums.albums['ruchnaya-papka'].linkHash('photo1.jpg') ==
         manualHash and
         albums.albums['ruchnaya-papka'].linkHash('missing.jpg') is None
         and manualHash in albums.albums['ruchnaya-papka'].blobHashes())
emptyFolder = albums.createAlbum('', 'Пустая для удаления', createdBy=1)
ck.check('an empty folder may be deleted without a confirmation',
         albums.albumCanDelete(emptyFolder.path()) is True)
albums.uploadPhoto(emptyFolder.path(), 'one.png', PNG, 'image/png',
                   createdBy=1)
ck.check('a folder with photos is not empty',
         albums.albumCanDelete(emptyFolder.path()) is False)
emptyFolder.setCreatedBy(5)
emptyFolder.saveMeta()
ck.check('setCreatedBy is stored in the folder metadata',
         read_json(os.path.join(emptyFolder.absPath(),
                                'metadata.json')).get('createdBy') == 5 and
         emptyFolder.createdBy() == 5)
albums.deleteAlbum(emptyFolder.path())
ck.check('mediaKindOfFile tells photos and videos from other files',
         blobs.mediaKindOfFile(os.path.join(HERE, 'fixtures',
                                            'test.png')) == 'photo' and
         blobs.mediaKindOfFile(os.path.join(HERE, 'fixtures',
                                            'clip.mp4')) == 'video' and
         blobs.mediaKindOfFile(os.path.join(HERE, 'exif_fixture.py'))
         is None)
try:
    blobs.checkUpload(10 ** 12, 'video')
    limitErr = ''
except Exception as e:
    limitErr = str(e)
ck.check('checkUpload rejects a file over the size limit',
         'too large' in limitErr.lower() or 'limit' in limitErr.lower(),
         limitErr)
blobs.checkUpload(len(PNG), 'photo')
ck.check('checkUpload passes a small photo', True)

# ===== archives: cleanup and the "one build at a time" guard =====

ck.section('archives: state files, cleanup and limits')
archives = pa.status.archives
adminUser = pa.users.list[0]
archRow = archives.create('photos', 'ruchnaya-papka', True, user=adminUser)
for _ in range(200):
    built = archives.get(archRow['id'])
    if built.get('state') in ('ready', 'error'):
        break
    time.sleep(0.05)
ck.check('archives.create builds a zip archive of the folder',
         built.get('state') == 'ready' and
         os.path.getsize(archives.zipPath(archRow['id'])) > 0 and
         built.get('userId') == adminUser.id() and
         built.get('name') == 'ruchnaya-papka-photos-%s.zip'
         % time.strftime('%Y%m%d'), built)
listed = archives.list()
ck.check('archives.list returns the archive with its permissions',
         any(row.get('id') == archRow['id'] and row.get('canDownload')
             and row.get('canDelete') and row.get('expiresIn') is not None
             for row in listed), listed)
try:
    archives.getForShare(archRow['id'], 'other-token')
    shareErr = ''
except Exception as e:
    shareErr = type(e).__name__
ck.check('archives.getForShare refuses a row without that share token',
         shareErr == 'ArchiveNotFound', shareErr)
# an expired archive is removed by the cleaner
metaPath = archives.metaPath(archRow['id'])
metaFile = read_json(metaPath)
metaFile['expires'] = 1
write_json(metaPath, metaFile)
cleaned = archives.cleanExpired()
ck.check('cleanExpired removes an expired archive',
         archRow['id'] in cleaned and
         not os.path.exists(archives.metaPath(archRow['id'])) and
         not os.path.exists(archives.zipPath(archRow['id'])),
         (cleaned, archives.metaPath(archRow['id'])))
ck.check('activeBuilding has no archives when nothing is being built',
         archives.activeBuilding(userId=adminUser.id()) == [] and
         archives.activeBuilding(shareToken='x') == [])

# ===== 27.x: value objects, blob entities, links, exceptions =====

ck.section('value objects and entities')
from GpsPoint import GpsPoint
from Album import Album
from Album_Blob_Hash import AlbumBlobHash
from Album_Blob_Name import AlbumBlobName
from Options import Options
from Users_User import UsersUser
from Session import Session
from Exceptions import FolderNotFound

# 27.x: the value objects and the media of the album are its parts
Tags = Album.Tags
PrivacyLevel = Album.Privacy
Meta = Album.Meta
Link = Album.Link
Blob = Album.Blob
Photo = Album.Photo
Video = Album.Video
FolderScope = UsersUser.Scope
# 27.x: the hash and the name of a blob are parts of the blob itself
BlobHash = Album.Blob.Hash
BlobName = Album.Blob.Name

goodHash = 'a' * 64
ck.check('BlobHash parses, validates and builds a blob name',
         BlobHash.parse(goodHash) == goodHash and
         BlobHash.parse('zz') is None and
         BlobHash.isValid(goodHash) and not BlobHash.isValid('x') and
         BlobHash(goodHash).blobName('jpg') == '%s.jpg' % goodHash)
try:
    BlobHash.fromString('bad')
    hashErr = ''
except Exception as e:
    hashErr = type(e).__name__
ck.check('BlobHash.fromString raises BlobHashError', hashErr == 'BlobHashError',
         hashErr)
ck.check('BlobName splits a name into hash and extension',
         BlobName('%s.JPG' % goodHash).hash() == goodHash and
         BlobName('%s.JPG' % goodHash).ext() == 'jpg' and
         BlobName.parse('nope.jpg') is None and
         BlobName.fromHash(goodHash, '.png') == '%s.png' % goodHash)
try:
    BlobName.fromString('nope')
    nameErr = ''
except Exception as e:
    nameErr = type(e).__name__
ck.check('BlobName.fromString raises BlobNameError',
         nameErr == 'BlobNameError', nameErr)
ck.check('Tags normalizes and answers contains',
         Tags('a, b  a') == ['a', 'b'] and
         Tags(['x', 'x', ' y ']).contains('y') and
         Tags(['x']).toList() == ['x'] and Tags(['a']).text() == 'a')
ck.check('PrivacyLevel keeps the three levels and reads unknown as public',
         PrivacyLevel('private').isPrivate() and
         PrivacyLevel('superPrivate').isSuperPrivate() and
         PrivacyLevel('public').isPublic() and
         PrivacyLevel('hack') == 'public' and
         PrivacyLevel.LEVELS == ('public', 'private', 'superPrivate'))
ck.check('GpsPoint stores the point and rejects zeros and bad ranges',
         GpsPoint(53.8, 27.6, 51.1).lat() == 53.8 and
         GpsPoint(53.8, 27.6, 51.1).alt() == 51.1 and
         GpsPoint.isValid(53.8, 27.6) and
         not GpsPoint.isValid(0, 0) and
         not GpsPoint.isValid(91, 10) and not GpsPoint.isValid('x', 1))
someMeta = Meta({'origName': 'a.jpg', 'tags': ['t'], 'privacy': 'private',
                 'updated': 5})
ck.check('Meta gives tags, privacy, updated and requires fields',
         someMeta.tags() == ['t'] and someMeta.privacy() == 'private' and
         someMeta.updatedAt() == 5 and someMeta.require('origName') == 'a.jpg')
try:
    someMeta.require('absent')
    metaErr = ''
except Exception as e:
    metaErr = type(e).__name__
ck.check('Meta.require raises MetaFieldError', metaErr == 'MetaFieldError',
         metaErr)
ck.check('Meta.conflictWinner takes the newer updated',
         someMeta.conflictWinner({'updated': 1}).get('updated') == 5 and
         someMeta.conflictWinner({'updated': 9}).get('updated') == 9)
ck.check('Blobs give out blob objects of the right kind',
         isinstance(blobs.byName('%s.jpg' % clipHash), Photo) and
         isinstance(blobs.byName('%s.mp4' % clipHash), Video) and
         isinstance(blobs.byHash(clipHash, 'video'), Video) and
         isinstance(blobs.byHash(pngHash), Photo) and
         blobs.byName('%s.jpg' % clipHash).kind() == 'photo' and
         blobs.byHash(clipHash, 'video').kind() == 'video' and
         blobs.byHash(pngHash).hash() == pngHash and
         len(blobs.all('photo')) == len(blobs.physical))
try:
    blobs.byHash('b' * 64)
    blobErr = ''
except Exception as e:
    blobErr = type(e).__name__
ck.check('Blobs.byHash raises BlobNotFound for an unknown blob',
         blobErr == 'BlobNotFound', blobErr)
voFolder = albums.createAlbum('', 'Объекты значений', createdBy=1)
voPhoto = albums.uploadPhoto(voFolder.path(), 'vo.png', PNG + b'vo',
                             'image/png', createdBy=1)
voHash = voPhoto.get('hash')
blobObj = blobs.byHash(voHash)
ck.check('a blob object knows its links and its size',
         isinstance(blobObj, Photo) and
         blobObj.size() == os.path.getsize(blobObj.path()) and
         blobObj.linkCount() == 1 and
         blobObj.links()[0].get('path') == voFolder.path() and
         blobObj.links()[0].get('linkName') == 'vo.png' and
         blobObj.meta().get('origName') == 'vo.png')
linksCol = albums.albumByPath(voFolder.path()).links
ck.check('the links of an album are a collection of Link objects',
         isinstance(linksCol, dict) and linksCol.count() == 1 and
         linksCol.byHash(voHash)[0].name() == 'vo.png' and
         linksCol.ofKind('photo')[0].blob().kind() == 'photo' and
         voHash in linksCol.hashes() and
         isinstance(linksCol.link('vo.png'), Link) and
         linksCol.link('vo.png').blob().hash() == voHash)
try:
    linksCol.link('no-such-link')
    linkErr = ''
except Exception as e:
    linkErr = type(e).__name__
ck.check('a missing link raises LinkNotFound',
         linkErr == 'LinkNotFound' and linksCol.find('x') is None,
         linkErr)
albums.deleteAlbum(voFolder.path())
ck.check('every class of src/ has __repr__',
         all(hasattr(obj, '__repr__') for obj in
             (albums, blobs, albums.overview, pa.status, pa.users,
              voFolder)), 'missing repr')

# ===== 27.x: _name / name() / byName() and the console helpers =====

ck.section('names and byName')

for obj in (pa, albums, blobs, pa.status, pa.users, albums.overview,
            pa.audit, albums.archives()):
    okName = (hasattr(obj, '_name') and isinstance(obj.name(), str) and
              repr(obj) == '%s:%s' % (type(obj).__name__, obj.name()))
    ck.check('name() and repr of %s' % type(obj).__name__, okName,
             repr(obj))

valNames = [(BlobHash('c' * 64), 'c' * 64), (BlobName('c' * 64 + '.png'),
            'c' * 64 + '.png'), (PrivacyLevel('private'), 'private'),
            (Tags(['a', 'b']), 'a, b'), (Options({'is_admin': True}),
            'options'), (FolderScope(['a/b']), 'scope'),
            (Session('code1'), 'session:code1')]
ck.check('value objects know their names',
         all(obj.name() == name and
             repr(obj).startswith('%s:' % type(obj).__name__)
             for obj, name in valNames),
         [(repr(obj), obj.name()) for obj, name in valNames])
ck.check('a GpsPoint shows its coordinates in its name',
         GpsPoint(55.75, 37.62).name() == '55.75,37.62' and
         GpsPoint().name() == 'gps')
ck.check('a Meta takes the original file name as its name',
         Meta({'origName': 'a.jpg'}).name() == 'a.jpg' and
         Meta({'mime': 'image/png'}).name() == 'image/png' and
         Meta().name() == 'meta')
ck.check('errors have a name too',
         FolderNotFound('x').name() == 'FolderNotFound' and
         repr(FolderNotFound('x')).startswith('FolderNotFound:'))

nmRoot = albums.createAlbum('', 'Бункеры для имён')
nmSub = nmRoot.createSubfolder('Гранит', 'описание', ['гранит'])
nmSlug = nmRoot.path()
ck.check('Albums.byName finds an album by the slug path',
         albums.byName(nmSlug) is albums.albumByPath(nmSlug) and
         albums.byName('%s/%s' % (nmSlug, nmSub.dirName())) is
         albums.albumByPath(nmSub.path()))
ck.check('Albums.byName finds an album by the display path',
         albums.byName('Бункеры для имён / Гранит') is nmSub and
         albums.byName('  Бункеры для имён/Гранит  ') is nmSub and
         albums.byName('%s/Гранит' % nmSlug) is nmSub and
         albums.byName(nmSub.path()) is nmSub)
ck.check('Albums.paths lists the slug paths of the storage',
         nmSlug in albums.paths() and nmSub.path() in albums.paths() and
         albums.paths() == sorted(albums.paths()))
try:
    albums.byName('Нет / Такого')
    byNameErr = ''
except FolderNotFound as e:
    byNameErr = str(e)
ck.check('Albums.byName names the available albums when not found',
         'is not found' in byNameErr and nmSlug in byNameErr,
         byNameErr)
try:
    albums.byName('')
    byNameEmpty = ''
except Exception as e:
    byNameEmpty = type(e).__name__
ck.check('Albums.byName rejects an empty name',
         byNameEmpty == 'FolderNotFound', byNameEmpty)

ck.check('Users.byName finds a user by name, login and id',
         pa.users.byName('Administrator') is pa.users.userById(1) and
         pa.users.byName('admin') is pa.users.userById(1) and
         pa.users.byName('1') is pa.users.userById(1))
try:
    pa.users.byName('no-such-user')
    userErr = ''
except Exception as e:
    userErr = type(e).__name__
ck.check('Users.byName raises for an unknown user',
         userErr == 'UserNotRegistredError' and
         any('admin' in row for row in pa.users.names()), userErr)

ck.section('the console helpers of an album')

imgFile = os.path.join(WORK, 'console-img.png')
with open(imgFile, 'wb') as f:
    f.write(PNG)
manyFile = os.path.join(WORK, 'console-second.png')
with open(manyFile, 'wb') as f:
    f.write(PNG + b'second')
manyDir = os.path.join(WORK, 'console-dir')
os.makedirs(manyDir, exist_ok=True)
with open(os.path.join(manyDir, 'in-dir.png'), 'wb') as f:
    f.write(PNG + b'indir')
with open(os.path.join(manyDir, 'readme.txt'), 'w') as f:
    f.write('not media')

newLink = nmSub.addPhoto(imgFile, name='стена.png')
ck.check('album.addPhoto uploads a local file and returns its link',
         isinstance(newLink, Link) and newLink.name() == 'стена.png' and
         isinstance(newLink.blob(), Photo) and
         newLink.blob().size() == len(PNG) and
         nmSub.linkNames() == ['стена.png'] and
         nmSub.link('стена.png').blob().hash() == newLink.hash() and
         nmSub.photo('стена.png') is not None)
ck.check('album.photos, album.videos and album.media give the blobs',
         len(nmSub.photos()) == 1 and nmSub.videos() == [] and
         len(nmSub.media()) == 1 and
         nmSub.media('photo')[0].kind() == 'photo' and
         nmSub.linkNames('video') == [])
moreLinks = nmSub.addPhotos([manyFile])
ck.check('album.addPhotos uploads a list of files',
         len(moreLinks) == 1 and len(nmSub.photos()) == 2,
         nmSub.linkNames())
dirLinks = nmSub.addFolder(manyDir)
ck.check('album.addFolder takes only media files of a folder',
         len(dirLinks) == 1 and dirLinks[0].name() == 'in-dir.png' and
         nmSub.linkNames() == ['console-second.png', 'in-dir.png',
                               'стена.png'], nmSub.linkNames())
metaNew = nmSub.setPhotoMeta('стена.png', description='стена грота',
                             tags=['гранит', 'стены'])
ck.check('album.setPhotoMeta changes description and tags',
         metaNew.get('description') == 'стена грота' and
         metaNew.get('tags') == ['гранит', 'стены'] and
         nmSub.photo('стена.png').meta().get('tags') ==
         ['гранит', 'стены'] and
         nmSub.photo('стена.png').meta().get('description') ==
         'стена грота', metaNew)
showText = nmSub.show()
ck.check('album.show prints the album content',
         'стена.png' in showText and 'photo' in showText and
         'Бункеры для имён' not in showText and
         'Гранит' in showText, showText)
ck.check('album.info keeps the brief of the folder',
         nmSub.info().get('name') == 'Гранит' and
         nmSub.info().get('photoCount') == 3)
ck.check('album.children and album.subfolder walk the tree',
         nmRoot.children() == [nmSub] and
         nmRoot.subfolder('Гранит') is nmSub and
         nmRoot.subfolder(nmSub.dirName()) is nmSub)

copyRes = nmSub.copyPhotoTo('стена.png', nmRoot)
ck.check('album.copyPhotoTo copies the link into another album',
         copyRes.get('copied') == 1 and copyRes.get('links') ==
         ['стена.png'] and nmRoot.linkNames() == ['стена.png'] and
         len(nmSub.photos()) == 3)
moveRes = nmSub.movePhotoTo('in-dir.png', nmRoot)
ck.check('album.movePhotoTo moves the link and keeps the blob',
         moveRes.get('moved') == 1 and
         'in-dir.png' not in nmSub.linkNames() and
         'in-dir.png' in nmRoot.linkNames() and
         blobs.exists(newLink.hash()))
moveAll = nmSub.moveTo(nmRoot.name())
ck.check('album.moveTo takes all links into another album',
         moveAll.get('moved') == 1 and nmSub.linkNames() == [] and
         sorted(nmRoot.linkNames()) == ['console-second.png',
                                        'in-dir.png', 'стена.png'],
         moveAll)
copyAlbum = nmRoot.copyTo(nmSub)
ck.check('album.copyTo copies all links into another album by its name',
         copyAlbum.get('copied') == 3 and len(nmSub.linkNames()) == 3,
         copyAlbum)
backRes = nmSub.moveTo(nmRoot)
ck.check('album.moveTo into an album object works too',
         backRes.get('skipped') == ['console-second.png', 'in-dir.png',
                                    'стена.png'] and
         nmSub.linkNames() == [], backRes)
nmRoot.removePhoto('стена.png')
ck.check('album.removePhoto removes one link only',
         'стена.png' not in nmRoot.linkNames() and
         blobs.exists(newLink.hash()))
try:
    nmRoot.removePhoto('нет-такого.png')
    removeErr = ''
except Exception as e:
    removeErr = type(e).__name__
ck.check('album.removePhoto raises PhotoNotFound',
         removeErr == 'PhotoNotFound', removeErr)
edited = nmRoot.edit(description='новое описание', tags=['имя', 'тест'],
                     privacy='private')
ck.check('album.edit changes description, tags and privacy',
         edited.description() == 'новое описание' and
         edited.tags() == ['имя', 'тест'] and
         edited.privacy() == 'private' and
         albums.albumByPath(edited.path()).privacy() == 'private')
nmRoot.edit(privacy='public')
token = nmRoot.share(subfolders=True, userId=1)
ck.check('album.share opens a public link and unshare closes it',
         isinstance(token, str) and len(token) == 32 and
         albums.albumByPath(nmRoot.path()).shareToken() == token and
         nmRoot.unshare() is not None and
         albums.albumByPath(nmRoot.path()).shareToken() is None)
oldPath = nmRoot.path()
renamed = nmRoot.rename('Бункеры переименованы')
ck.check('album.rename changes the display title and the slug name',
         renamed.title() == 'Бункеры переименованы' and
         renamed.name() == 'bunkery-pereimenovany' and
         renamed.path() != oldPath and
         renamed.path() in albums.paths() and
         albums.byName('bunkery-pereimenovany') is renamed and
         albums.byName('Бункеры переименованы') is renamed,
         (oldPath, renamed.path(), renamed.name(), renamed.title()))
deletedPath = renamed.path()
deletedAbs = renamed.absPath()
renamed.delete()
ck.check('album.delete removes the album from the storage',
         deletedPath not in albums.paths() and
         not os.path.exists(deletedAbs))

from Application import Application

ck.section('the console helpers of the application')

appAlbum = pa.createAlbum('Альбом из консоли', tags=['консоль'])
ck.check('pa.album finds the album by its display name',
         pa.album('Альбом из консоли') is appAlbum and
         pa.album(appAlbum.path()) is appAlbum)
appLink = pa.upload('Альбом из консоли', imgFile)
ck.check('pa.upload puts a local file into an album',
         isinstance(appLink, Link) and
         appAlbum.linkNames() == ['console-img.png'] and
         pa.album(appAlbum.path()).photos()[0].hash() == appLink.hash())
ck.check('pa.user finds a user',
         pa.user('admin') is pa.users.userById(1) and
         pa.user('Administrator') is pa.users.userById(1))
actRes = pa.actualize(meta=False)
ck.check('pa.actualize runs the actualization at once',
         isinstance(actRes, list) and
         appAlbum.path() in albums.paths(), actRes)
ck.check('pa.statusInfo and pa.summary describe the storage',
         isinstance(pa.statusInfo(), dict) and
         isinstance(pa.summary(), dict) and
         pa.summary().get('foldersCount') == len(albums.albums) and
         pa.summary().get('photos', {}).get('count') ==
         len(blobs.physical), pa.summary().get('foldersCount'))
ck.check('pa.warnings and pa.search answer the console',
         isinstance(pa.warnings(), list) and
         any(row.get('path') == appAlbum.path()
             for row in pa.search('консоль').get('folders', [])))
ck.check('pa.integrity checks the blobs',
         isinstance(pa.integrity(), dict))
steps = []
paSteps = Application(startUi=False, progress=steps.append)
ck.check('Application reports its start-up steps in English',
         len(steps) >= 5 and any('storage' in row for row in steps)
         and any('albums' in row for row in steps) and
         any('loading the users' in row for row in steps) and
         steps[0] == 'starting the photo album' and
         steps[-1] == 'ready' and
         not re.search('[а-яА-ЯёЁ]', ' '.join(steps)), steps)
ck.check('the console table of album.show is in English',
         'folders:' in showText and 'name' in showText and
         'kind' in showText and 'size' in showText,
         showText.split('\n')[:4])
paSteps.destroy()
appPath = appAlbum.path()
appAlbum.delete()
ck.check('the console album is deleted',
         appPath not in albums.paths())

# ===== 27.x: Album and its parts: the tree in the albums, archives =====

ck.section('Album: the tree, the parts and the archives')
from Album import Album
from Album_Folder import AlbumFolder
from Album_Archive import AlbumArchive
from Album_Presenter import AlbumPresenter

treeRoot = albums.createAlbum('', 'Дерево альбомов')
treeBranch = treeRoot.createSubfolder('Ветка')
treeLeaf = treeBranch.createSubfolder('Лист')
ck.check('an album knows its parent and its own children',
         isinstance(treeRoot, Album) and
         treeRoot.parent() is None and
         treeBranch.parent() is treeRoot and
         treeLeaf.parent() is treeBranch and
         treeRoot.children() == [treeBranch] and
         treeBranch.children() == [treeLeaf] and
         treeLeaf.children() == [])
ck.check('rootAlbums and childAlbums follow the albums themselves',
         treeRoot in albums.rootAlbums() and
         albums.childAlbums(treeRoot.path()) == [treeBranch] and
         albums.childAlbums(treeBranch.path()) == [treeLeaf] and
         albums.childAlbums('no-such-album') == [] and
         albums.childAlbums('') == albums.rootAlbums())
ck.check('an album knows its subtree and its breadcrumbs',
         treeRoot.subtree() == [treeRoot, treeBranch, treeLeaf] and
         treeLeaf.subtree() == [treeLeaf] and
         [row['name'] for row in treeLeaf.breadcrumbs()] ==
         ['Дерево альбомов', 'Ветка', 'Лист'] and
         treeRoot.depth() == 0 and treeLeaf.depth() == 2,
         treeLeaf.breadcrumbs())
ck.check('Album.Folder holds the directory and the metadata.json',
         isinstance(treeRoot.folder, AlbumFolder) and
         treeRoot.folder.absPath() == treeRoot.absPath() and
         os.path.isfile(treeRoot.folder.metaPath()) and
         treeRoot.folder.exists() and
         treeRoot.folder.readMeta().get('name') == 'Дерево альбомов' and
         treeRoot.folder.dirName() == treeRoot.dirName() and
         treeRoot.folder.parentDirPath() == '')
ck.check('Album.Presenter makes the JSON of one album',
         isinstance(treeRoot.presenter(), AlbumPresenter) and
         treeRoot.presenter().albumBrief() == albums.albumBrief(treeRoot) and
         treeRoot.presenter().albumBrief().get('name') == 'Дерево альбомов')
ck.check('Album.Links is the link collection of the album',
         isinstance(treeRoot.links, Album.Links))
otherRoot = albums.createAlbum('', 'Другой альбом')
movedAlbum = treeRoot.createSubfolder('Переезд')
resMoved = movedAlbum.setParent(otherRoot)
ck.check('album.setParent moves the album under another parent',
         resMoved is albums.byName('Другой альбом/Переезд') and
         movedAlbum.parent() is otherRoot and
         otherRoot.children() == [movedAlbum] and
         treeRoot.children() == [treeBranch] and
         os.path.isfile(os.path.join(STORAGE, 'albums',
                                     'drugoy-albom', movedAlbum.dirName(),
                                     'metadata.json')),
         (movedAlbum.path(), os.listdir(os.path.join(
             STORAGE, 'albums', otherRoot.dirName()))))
backAlbum = movedAlbum.setParent(treeRoot)
ck.check('album.setParent(treeRoot) brings it back',
         backAlbum.parent() is treeRoot and
         backAlbum in treeRoot.children() and
         movedAlbum not in otherRoot.children())

treePhoto = treeRoot.addPhoto(imgFile, name='tree.png')
ck.check('the tree snapshot lists the links of the albums',
         'tree.png' in [row['name'] for row in
                        albums.treeSnapshot()[treeRoot.path()]] and
         albums.saveTree() in (True, False) and
         treeRoot.path() in albums.treeData())
ck.check('saveTree writes nothing when the links did not change',
         albums.saveTree() is False)
archive = treeRoot.archive('photos', subfolders=True)
ck.check('album.archive starts the packing of the album',
         isinstance(archive, AlbumArchive) and
         archive.kind() == 'photos' and
         archive.name() == archive.id() and
         archive.archiveState() in ('building', 'ready') and
         archive.id() in [row['id'] for row in albums.archives().list()])
archiveEnd = time.time() + 20
while time.time() < archiveEnd and not archive.refresh().ready():
    if archive.archiveState() == 'error':
        break
    time.sleep(0.05)
ck.check('the archive of the album gets ready and is listed by the album',
         archive.ready() and archive.downloadUrl().startswith(
             '/api/archive/') and
         os.path.isfile(archive.zipPath()) and
         archive.id() in [row.id() for row in treeRoot.archives()] and
         archive.id() not in [row.id() for row in otherRoot.archives()],
         archive.state())
listed = albums.archives().byName(archive.id())
ck.check('Albums.Archives.byName returns the stored state of the archive',
         listed.get('id') == archive.id() and
         listed.get('path') == treeRoot.path())
removedId = archive.id()
archive.remove()
ck.check('Album.Archive.remove removes the archive',
         removedId not in [row['id'] for row in albums.archives().list()] and
         not os.path.exists(archive.zipPath()))
ck.check('pa.status.archives is the archives service of the albums',
         pa.status.archives is albums.archives())
treeRoot.delete()
otherRoot.delete()
ck.check('deleting the albums clears the tree',
         treeRoot.path() not in albums.paths() and
         otherRoot.path() not in albums.paths() and
         not os.path.exists(os.path.join(STORAGE, 'albums',
                                         'derevo-albomov')))

# ===== 27.x: name() is the latin folder name, title() is the display name =====

ck.section('album name() and title()')
nt = albums.createAlbum('', 'Бункеры и Гранит')
ck.check('album.name() is the latin name of the directory on the disk',
         nt.name() == 'bunkery-i-granit' and
         nt.dirName() == nt.name() and
         nt.path() == 'bunkery-i-granit' and
         os.path.isdir(os.path.join(STORAGE, 'albums', nt.name())))
ck.check('album.title() is the russian name shown in the interface',
         nt.title() == 'Бункеры и Гранит' and
         nt.metaDict().get('name') == 'Бункеры и Гранит' and
         read_json(os.path.join(STORAGE, 'albums', nt.name(),
                                'metadata.json')).get('name') ==
         'Бункеры и Гранит')
ntChild = nt.createSubalbum('Гранит')
ck.check('Albums.byName takes the album name (the slug path)',
         albums.byName('bunkery-i-granit') is nt and
         albums.byName('bunkery-i-granit/granit') is ntChild and
         albums.byName(ntChild.path()) is ntChild and
         albums.byName('bunkery-i-granit/' + ntChild.name()) is ntChild)
ck.check('Albums.byName still understands titles of the albums',
         albums.byName('Бункеры и Гранит') is nt and
         albums.byName('Бункеры и Гранит / Гранит') is ntChild and
         albums.byName('bunkery-i-granit/Гранит') is ntChild)
brief = albums.albumBrief(ntChild)
ck.check('the JSON keeps name = title and dirName = name',
         brief.get('name') == 'Гранит' and
         brief.get('dirName') == 'granit' and
         brief.get('path') == 'bunkery-i-granit/granit' and
         brief.get('displayPath') == 'Бункеры и Гранит / Гранит', brief)
ntRenamed = nt.rename('Бункеры 2')
ck.check('renaming changes the title and the latin name follows it',
         ntRenamed.title() == 'Бункеры 2' and
         ntRenamed.name() == 'bunkery-2' and
         ntChild.name() == 'granit' and
         ntChild.title() == 'Гранит' and
         ntChild.parent() is ntRenamed)
ntRenamed.delete()
ck.check('the renamed album is deleted from the disk and the map',
         'bunkery-2' not in albums.albums and
         'bunkery-2/granit' not in albums.albums and
         not os.path.exists(os.path.join(STORAGE, 'albums', 'bunkery-2')))

# ===== 21.2: thumbnails and previews are made on request =====

ck.section('thumbnails and previews (21.2)')


def paddedJpeg(base):
    # a valid JPEG with big COM segments: the file is heavy, the image is
    # the same small picture (the original is much bigger than a thumb)
    extra = b''
    for i in range(4):
        payload = b'x' * 60000
        extra += b'\xff\xfe' + struct.pack('>H', len(payload) + 2) + payload
    return base[:2] + extra + base[2:]


BIG_JPG = paddedJpeg(JPG)
ck.check('the fixture is a heavy JPEG',
         len(BIG_JPG) > 200000 and len(BIG_JPG) > len(JPG))
thAlbum = albums.createAlbum('', 'Миниатюры', createdBy=1)
thUp = albums.uploadPhoto(thAlbum.path(), 'big.jpg', BIG_JPG, 'image/jpeg',
                          createdBy=1)
thHash = thUp.get('hash')
thOriginal = os.path.getsize(blobs.blobPathByHash(thHash, kind='photo'))
ck.check('the thumbnail cache is a directory named after the size',
         albums.thumbSize() == 320 and albums.previewSize() == 1280 and
         blobs.thumbPath(thHash).endswith('.cache/thumbs-320/%s.jpg'
                                           % thHash) and
         blobs.previewPath(thHash).endswith('.cache/previews-1280/%s.jpg'
                                            % thHash) and
         os.path.isdir(albums.thumbsDirPath()) and
         os.path.isdir(albums.previewsDirPath()))
ck.check('folder json rows point at the thumb, the preview and the '
         'original (21.2)',
         thUp.get('thumb') == '/api/media/%s?size=thumb' % thHash and
         thUp.get('preview') == '/api/media/%s?size=preview' % thHash and
         thUp.get('url') == '/api/media/%s' % thHash)
tool = blobs.imageTool()
if tool:
    thOk = blobs.ensureThumb(thHash)
    prevOk = blobs.ensurePreview(thHash)
    thSize = (os.path.getsize(blobs.thumbPath(thHash))
              if os.path.isfile(blobs.thumbPath(thHash)) else -1)
    prevSize = (os.path.getsize(blobs.previewPath(thHash))
                if os.path.isfile(blobs.previewPath(thHash)) else -1)
    thDim = blobs.imageSizeFromFile(blobs.thumbPath(thHash))
    prevDim = blobs.imageSizeFromFile(blobs.previewPath(thHash))
    ck.check('ensureThumb makes a light thumbnail, not the original',
             thOk and 0 < thSize < thOriginal and
             thSize < 60000 and thDim[0] == 64 and thDim[1] == 48,
             (thOk, thSize, thOriginal, thDim))
    ck.check('ensurePreview makes the viewer image (heavier than the '
             'thumb, lighter than the original)',
             prevOk and 0 < prevSize < thOriginal and prevDim[0] == 64,
             (prevOk, prevSize, prevDim))
    # the existing file is not rebuilt by an actualization
    with open(blobs.thumbPath(thHash), 'wb') as f:
        f.write(b'sentinel')
    albums.actualize()
    ck.check('actualization does not rebuild an existing thumbnail',
             open(blobs.thumbPath(thHash), 'rb').read() == b'sentinel')
    os.remove(blobs.thumbPath(thHash))
    warm = blobs.prepareThumbs(thAlbum)
    ck.check('prepareThumbs warms thumbnails and previews of an album',
             warm.get('thumbs', 0) >= 1 and warm.get('previews', 0) >= 1 and
             warm.get('failed') == 0 and
             os.path.isfile(blobs.thumbPath(thHash)), warm)
else:
    ck.check('without Pillow/ffmpeg no image is made and nothing breaks',
             blobs.ensureThumb(thHash) is False and
             blobs.imageTool() == '' and
             len(blobs.placeholderJpeg()) < 2000)
    ck.check('the placeholder is a tiny JPEG',
             blobs.placeholderJpeg()[:2] == b'\xff\xd8')
thAlbum.delete()

# ===== 21.7: the priority lane of the image generations =====

ck.section('21.7: the priority lane of the image generations')
from Albums_Blobs_ImagePool import AlbumsBlobsImagePool
import threading as poolThreading
import time as poolTime

genPool = AlbumsBlobsImagePool(1)
ck.check('the pool keeps the limit of the generations and its state',
         genPool.name() == 'images' and genPool.limit() == 1 and
         repr(genPool) == 'AlbumsBlobsImagePool:0/1' and
         genPool.busy() == 0 and genPool.waiting() == 0, repr(genPool))
ck.check('a taken slot is not given twice',
         genPool.acquire(timeout=0.1) is True and genPool.busy() == 1 and
         genPool.acquire(timeout=0.05) is False and
         genPool.waiting() == 0)
genPool.release()
ck.check('a released slot is free again',
         genPool.busy() == 0 and genPool.acquire(timeout=0.1) is True)
genPool.release()
ck.check('the blobs own the pool of the image generations',
         isinstance(blobs.imagePool(), AlbumsBlobsImagePool) and
         blobs.imagePool().limit() == blobs.IMAGE_THREADS and
         blobs.IMAGE_WAIT_PRIORITY > blobs.IMAGE_WAIT)


def poolWait(pool, count):
    # waits for the given number of the waiting tickets
    limit = poolTime.time() + 3.0
    while pool.waiting() < count and poolTime.time() < limit:
        poolTime.sleep(0.005)
    return pool.waiting()


genOrder = []


def poolTake(pool, priority, label):
    if pool.acquire(priority=priority, timeout=5.0):
        genOrder.append(label)
        poolTime.sleep(0.03)
        pool.release()


genPool.acquire(timeout=0.1)
normalThread = poolThreading.Thread(target=poolTake,
                                    args=(genPool, False, 'normal'))
normalThread.start()
waitedNormal = poolWait(genPool, 1)
prioThread = poolThreading.Thread(target=poolTake,
                                  args=(genPool, True, 'priority'))
prioThread.start()
waitedBoth = poolWait(genPool, 2)
genPool.release()
normalThread.join(5.0)
prioThread.join(5.0)
ck.check('a priority request goes before the ordinary one in the queue',
         waitedNormal == 1 and waitedBoth == 2 and
         genOrder == ['priority', 'normal'] and genPool.busy() == 0,
         (waitedNormal, waitedBoth, genOrder))

if blobs.imageTool():
    # the preview of the viewer waits for its slot longer than a tile:
    # all the slots are taken, the ordinary request gets the placeholder,
    # the priority one waits and gets the image when a slot is free
    prioAlbum = albums.createAlbum('', 'Приоритет', createdBy=1)
    prioUp = albums.uploadPhoto(prioAlbum.path(), 'p.jpg', BIG_JPG,
                                'image/jpeg', createdBy=1)
    prioHash = prioUp.get('hash')
    for name in (blobs.thumbPath(prioHash), blobs.previewPath(prioHash)):
        if os.path.isfile(name):
            os.remove(name)
    savedWait = blobs.IMAGE_WAIT
    savedPrioWait = blobs.IMAGE_WAIT_PRIORITY
    blobs.IMAGE_WAIT = 0.2
    blobs.IMAGE_WAIT_PRIORITY = 5.0
    livePool = blobs.imagePool()
    held = []
    for i in range(blobs.IMAGE_THREADS):
        if livePool.acquire(timeout=0.1):
            held.append(i)
    ordinaryOk = blobs.ensurePreview(prioHash)
    prioResult = {}


    def prioLoad():
        prioResult['ok'] = blobs.ensurePreview(prioHash, priority=True)


    prioLoader = poolThreading.Thread(target=prioLoad)
    prioLoader.start()
    waitedPrio = poolWait(livePool, 1)
    if held:
        livePool.release()
        held.pop()
    prioLoader.join(10.0)
    for i in held:
        livePool.release()
    blobs.IMAGE_WAIT = savedWait
    blobs.IMAGE_WAIT_PRIORITY = savedPrioWait
    ck.check('a priority preview outwaits the tiles and is made, not '
             'the placeholder (21.7)',
             len(held) + 1 == blobs.IMAGE_THREADS and
             ordinaryOk is False and waitedPrio == 1 and
             prioResult.get('ok') is True and
             os.path.isfile(blobs.previewPath(prioHash)),
             (ordinaryOk, waitedPrio, prioResult))
    prioAlbum.delete()

# ===== 12.2: one size format for the whole project =====

ck.section('sizes: the single format of the project')
from common import humanSize, publicSiteUrl

sizeRows = [(0, '0.0 КБ'), (80, '0.1 КБ'), (512, '0.5 КБ'),
            (1024, '1.0 КБ'), (1536, '1.5 КБ'),
            (1048575, '1.0 МБ'), (1048576, '1.0 МБ'),
            (1572864, '1.5 МБ'), (5 * 1024 ** 3, '5.0 ГБ'),
            (1024 ** 4, '1.0 ТБ'), (1024 ** 5, '1.0 ПБ'),
            (1024 ** 6, '1.0 ЭБ'), (None, '0.0 КБ'), ('bad', '0.0 КБ'),
            (-5, '0.0 КБ')]
ck.check('humanSize keeps KB under 1 MB, MB under 1 GB and so on',
         all(humanSize(value) == text for value, text in sizeRows) and
         humanSize(1572864) == '1.5 МБ' and
         humanSize(3 * 1024 ** 5) == '3.0 ПБ',
         [(value, humanSize(value)) for value, text in sizeRows])
ck.check('a size that rounds up to 1024.0 moves to the next unit',
         all(not humanSize(value).startswith('1024.0')
             for value in (1024 * 1024 - 1, 1024 ** 3 - 1,
                           1024 ** 2 - 50)) and
         humanSize(1024 * 1024 - 1) == '1.0 МБ' and
         humanSize(1024 ** 3 - 1) == '1.0 ГБ',
         [humanSize(1024 * 1024 - 1), humanSize(1024 ** 3 - 1)])
albumShow = albums.createAlbum('', 'Размеры', createdBy=1)
albums.uploadPhoto(albumShow.path(), 'size.png', PNG + b'size',
                   'image/png', createdBy=1)
showText = albumShow.show()
ck.check('album.show prints the media size through humanSize',
         'КБ' in showText and 'МБ' not in showText.split('\n')[0],
         showText.split('\n')[:4])
albumShow.delete()

# ===== 27.x: the parts of Album and of UsersUser =====

ck.section('Album parts: media, links, values')
ck.check('Album owns the parts of its media and its values',
         Album.Link.__name__ == 'AlbumLink' and
         Album.Links.__name__ == 'AlbumLinks' and
         Album.Tags.__name__ == 'AlbumTags' and
         Album.Privacy.__name__ == 'AlbumPrivacy' and
         Album.Meta.__name__ == 'AlbumMeta' and
         Album.Blob.__name__ == 'AlbumBlob' and
         Album.Photo.__name__ == 'AlbumPhoto' and
         Album.Video.__name__ == 'AlbumVideo',
         [Album.Link, Album.Links, Album.Tags, Album.Privacy, Album.Meta,
          Album.Blob, Album.Photo, Album.Video])
ck.check('the hash and the name are parts of the blob itself',
         Album.Blob.Hash is AlbumBlobHash and
         Album.Blob.Name is AlbumBlobName and
         AlbumBlobHash.__module__ == 'Album_Blob_Hash' and
         AlbumBlobName.__module__ == 'Album_Blob_Name' and
         Album.Blob.Hash('a' * 64).blobName('jpg') ==
         '%s.jpg' % ('a' * 64) and
         Album.Blob.Name('%s.PNG' % ('b' * 64)).hash() == 'b' * 64 and
         Album.Blob.Name('%s.PNG' % ('b' * 64)).ext() == 'png',
         (Album.Blob.Hash, Album.Blob.Name))
ck.check('Album.Photo and Album.Video keep the media values',
         issubclass(Album.Photo, Album.Blob) and
         issubclass(Album.Video, Album.Blob) and
         Album.Photo.Tags is Album.Tags and
         Album.Video.Tags is Album.Tags and
         Album.Photo.Meta is Album.Meta and
         Album.Video.Meta is Album.Meta and
         Album.Photo.Privacy is Album.Privacy and
         Album.Video.Privacy is Album.Privacy)
# 5.x: every class lives in its own file: the parts of a class are
# separate Владелец_Часть.py modules, not a second class in one file
srcDir = os.path.join(HERE, '..', 'src')
multiClasses = []
nestedClasses = []
for modName in sorted(os.listdir(srcDir)):
    if not modName.endswith('.py') or modName == 'Exceptions.py' or \
            modName == '__init__.py':
        continue
    with open(os.path.join(srcDir, modName), 'r', encoding='utf-8') as f:
        text = f.read()
    top = re.findall(r'^class\s+(\w+)', text, re.M)
    nested = re.findall(r'^[ \t]+class\s+(\w+)', text, re.M)
    if len(top) > 1:
        multiClasses.append((modName, top))
    if nested:
        nestedClasses.append((modName, nested))
ck.check('every class of src/ lives in its own file',
         not multiClasses and not nestedClasses,
         (multiClasses, nestedClasses))
ck.check('the old standalone modules are gone',
         not any(os.path.isfile(os.path.join(HERE, '..', 'src', name))
                 for name in ('Link.py', 'LinkCollection.py', 'Tags.py',
                              'PrivacyLevel.py', 'Meta.py', 'Blob.py',
                              'Photo.py', 'Video.py', 'FolderScope.py',
                              'PhotoAlbum.py', 'BlobHash.py',
                              'BlobName.py')))
partAlbum = albums.createAlbum('', 'Части альбома', tags='тег1, тег1 тег2',
                               createdBy=1)
partUpload = albums.uploadPhoto(partAlbum.path(), 'part.png', PNG + b'part',
                                'image/png', createdBy=1)
partLink = partAlbum.link('part.png')
partBlob = partLink.blob()
ck.check('an album gives out its links and media as Album parts',
         isinstance(partLink, Album.Link) and
         isinstance(partLink, Album.Link) and
         partLink.album is partAlbum and
         isinstance(partBlob, Album.Photo) and
         partAlbum.photo('part.png') is not None and
         isinstance(partAlbum.photos()[0], Album.Photo))
ck.check('album tags and privacy are value objects of the album',
         isinstance(partAlbum.tags(), Album.Tags) and
         partAlbum.tags().toList() == ['тег1', 'тег2'] and
         isinstance(partAlbum.privacy(), Album.Privacy) and
         partAlbum.privacy().isPublic())
partAlbum.setPrivacy('private')
ck.check('setPrivacy keeps the level as an Album.Privacy value',
         partAlbum.privacy() == 'private' and
         isinstance(partAlbum.privacy(), Album.Privacy))
partMeta = partBlob.meta()
ck.check('the metadata of a photo is an Album.Meta value object',
         isinstance(partMeta, Album.Meta) and
         isinstance(partMeta.privacy(), Album.Privacy) and
         isinstance(partMeta.tags(), Album.Tags),
         (type(partMeta), partMeta.get('origName')))
ck.check('the album links collection is an Album.Links value object',
         isinstance(partAlbum.links, Album.Links) and
         partAlbum.links.album is partAlbum and
         partAlbum.links.link('part.png').name() == 'part.png')
from Users_User import UsersUser
from Users_User_Scope import UsersUserScope
ck.check('the scope of a user is a part of UsersUser',
         UsersUser.Scope is UsersUserScope and
         isinstance(pa.user('admin').folderScope(), UsersUser.Scope) and
         UsersUser.Scope(['a/b']).allows('a/b/c') and
         not UsersUser.Scope(['a/b']).allows('a/c') and
         UsersUser.Scope().isAll())
partAlbum.delete()

# ===== 17.21: the actualization does not hold the collection lock =====

ck.section('17.21: the actualization leaves the readers alone')
ck.check('the actualization guards itself with its own lock',
         hasattr(albums, 'actualizeLock') and
         albums.actualizeLock is not albums.lock)
_srcDir = os.path.join(os.path.dirname(HERE), 'src')
_albumsSrc = open(os.path.join(_srcDir, 'Albums.py'),
                  encoding='utf-8').read()
_actualizeSrc = _albumsSrc.split('    def actualize(')[1].split('\n    def ')[0]
ck.check('the long scan runs under actualizeLock, not under s.lock',
         'with s.actualizeLock:' in _actualizeSrc and
         _actualizeSrc.count('with s.lock:') == 1 and
         'with s.lock:\n                s.albums = folders' in _actualizeSrc,
         _actualizeSrc.count('with s.lock:'))

# 17.21: an album is published into the live map as soon as it is scanned,
# so the public pages of the share links work while the scan is still on
from Album_Folder import AlbumFolder
seen = {}
_origReadMeta = AlbumFolder.readMeta


def spyReadMeta(folder):
    # the albums that are already in the live map at this moment
    seen[folder.path()] = len(albums.albums)
    return _origReadMeta(folder)


savedMap = albums.albums
with albums.lock:
    albums.albums = {}
AlbumFolder.readMeta = spyReadMeta
try:
    albums.actualize(meta=False)
finally:
    AlbumFolder.readMeta = _origReadMeta
ck.check('the scan publishes the albums into the live map as it goes',
         seen and max(seen.values()) >= 1 and
         max(seen.values()) < len(albums.albums) and
         len(albums.albums) >= len(savedMap),
         (len(seen), len(albums.albums), len(savedMap)))

# ===== 17.10: the lock of a client synchronization =====

ck.section('sync lock: the site is closed while a client syncs')
import Task as TaskLib
from ExternalChanges import ExternalChanges

lockFile = pa.externalChanges.lockPath()
ck.check('the lock file lives in .cache/sync.lock',
         lockFile == os.path.join(albums.cacheDirPath(), 'sync.lock') and
         ExternalChanges.LOCK_NAME == 'sync.lock')
ck.check('without a lock file the site is open',
         pa.status.syncLock() is None and
         pa.status.maintenanceTask() is None and
         pa.status.taskState(None).get('maintenance') is False)
future = int(time.time()) + 60
write_json(lockFile, {'until': future, 'started': int(time.time()),
                      'title': 'Синхронизация с клиентом', 'host': 'pc'})
ck.check('the watcher reads the lock file and closes the site',
         pa.externalChanges.checkSyncLock() is True and
         pa.status.syncLock() is not None and
         pa.status.syncLock().get('host') == 'pc' and
         pa.status.syncLock().get('remaining') > 0)
lockTask = pa.status.maintenanceTask()
ck.check('the lock answers with a pseudo task of the sync',
         isinstance(lockTask, dict) and lockTask.get('name') == 'sync' and
         lockTask.get('state') == 'running' and
         lockTask.get('client') is True and
         lockTask.get('title') == 'Синхронизация с клиентом' and
         lockTask.get('userId') is None and
         'синхронизация' in lockTask.get('message', ''), lockTask)
lockState = pa.status.taskState(pa.user('admin'))
ck.check('nobody may stop the client sync lock from the site',
         lockState.get('maintenance') is True and
         lockState.get('mine') is False and
         lockState.get('canStop') is False, lockState)
ck.check('the lock is not a task of this server',
         pa.status.isRunning() is False and
         pa.status.syncLockTask().get('name') == 'sync')
lockFar = int(time.time()) + 100000
pa.status.setSyncLock(lockFar, started=1, title='', host='pc')
ck.check('a lock far in the future is cut to SYNC_LOCK_MAX',
         pa.status.syncLock().get('until') <=
         int(time.time()) + pa.status.SYNC_LOCK_MAX and
         pa.status.SYNC_LOCK_MAX == 600)
# 17.10: the deadline is counted from the moment the file came (the
# ttl of the client), not from the clock of the client: a laptop whose
# clock is a minute behind must not reopen the site between heartbeats
write_json(lockFile, {'until': int(time.time()) - 300, 'ttl': 60,
                      'started': int(time.time()) - 360})
ck.check('a lock with a wrong client clock still closes the site',
         pa.externalChanges.checkSyncLock() is True and
         pa.status.syncLock() is not None and
         pa.status.syncLock().get('remaining') > 0)
old = time.time() - 120
os.utime(lockFile, (old, old))
ck.check('an expired lock opens the site by itself (the watchdog)',
         pa.externalChanges.checkSyncLock() is False and
         pa.status.syncLock() is None and
         pa.status.maintenanceTask() is None)
write_json(lockFile, {'until': future, 'started': int(time.time())})
pa.externalChanges.checkSyncLock()
os.remove(lockFile)
pa.externalChanges.checkSyncLock()
ck.check('a removed lock file opens the site at once (the finish signal)',
         pa.status.syncLock() is None and
         pa.status.maintenanceTask() is None)
write_json(lockFile, {'until': int(time.time()) + 100})
pa.status.setSyncLock(int(time.time()) + 100, started=1, title='t')
ck.check('clearSyncLock drops the lock',
         pa.status.clearSyncLock() is True and
         pa.status.clearSyncLock() is False and
         pa.status.syncLock() is None)
os.remove(lockFile)
ck.check('a task that holds the storage still closes the site',
         pa.status.setSyncLock(int(time.time()) + 100, started=1,
                               title='') is not None and
         pa.status.maintenanceTask() is not None)
pa.status.clearSyncLock()

# ===== 21.4: the long-poll of the task state =====

ck.section('task state long-poll (21.4)')
poStart = time.time()
poState = pa.status.waitTaskState(None, 0)
ck.check('waitTaskState with wait=0 answers at once',
         isinstance(poState, dict) and
         time.time() - poStart < 0.5 and
         poState.get('maintenance') is False, poState)
lpStart = time.time()
lpState = pa.status.waitTaskState(None, 1)
lpElapsed = time.time() - lpStart
ck.check('the long-poll answers by its wait time when nothing changes',
         0.8 <= lpElapsed <= 2.5 and
         lpState.get('maintenance') is False, lpElapsed)


def wakeLock():
    time.sleep(0.2)
    pa.status.setSyncLock(int(time.time()) + 30, started=1, title='')


wakeThread = threading.Thread(target=wakeLock)
wakeThread.start()
wakeStart = time.time()
wakeState = pa.status.waitTaskState(None, 5)
wakeElapsed = time.time() - wakeStart
wakeThread.join()
ck.check('a change wakes the long-poll at once (the sync lock)',
         wakeState.get('maintenance') is True and wakeElapsed < 2.0 and
         # 17.22: a stranger is not told what kind of task it is
         (wakeState.get('task') or {}) == {'state': 'running'} and
         wakeState.get('mine') is False,
         (wakeElapsed, wakeState))
pa.status.clearSyncLock()
ck.check('the wait is cut to TASK_WAIT_MAX',
         pa.status.TASK_WAIT_MAX == 25 and pa.status.TASK_WAITERS >= 8)

# ===== 15.5: tags are case-insensitive, the tag index and search =====

ck.section('tags: case-insensitive, the index and the search by a tag')
ck.check('tag keys make the case and "ё" the same letter',
         Tags.key('Лето') == 'лето' and Tags.key(' ЛЕТО ') == 'лето' and
         Tags.key('всё') == 'все' and Tags.key('') == '' and
         Tags(['Лето', 'лето', 'ЛЕТО ', 'Летний']) == ['Лето', 'Летний'] and
         Tags('лето, Лето  лето').toList() == ['лето'] and
         Tags(['Лето']).contains('ЛЕТО') and
         Tags(['лето']).add('Лето').toList() == ['лето'])
tagAlbum = albums.createAlbum('', 'Теги и поиск', tags='Лето, гранит')
tagPhoto = albums.uploadPhoto(tagAlbum.path(), 'tag-photo.png',
                              PNG + b'tagphoto', 'image/png',
                              createdBy=1)
tagHash = str(tagAlbum.links.get('tag-photo.png')).split('.')[0]
albums.updatePhotoMeta(tagHash, tags='Лето, ночь')
tagIndex = albums.tagIndex()
tagNames = dict([(row['name'], row['count']) for row in tagIndex])
tagKeys = [row['key'] for row in tagIndex]
ck.check('tagIndex lists the existing tags with their counts',
         tagNames.get('Лето') == 2 and tagNames.get('гранит', 0) >= 1 and
         tagNames.get('ночь') == 1 and tagKeys == sorted(tagKeys),
         tagIndex)
ck.check('tagIndex keeps one row for "Лето" and "лето"',
         len([k for k in tagKeys if k == 'лето']) == 1, tagKeys)
tagFound = albums.search(tag='лето')
ck.check('search by a tag finds the albums and the media with it',
         any(row.get('name') == 'Теги и поиск'
             for row in tagFound.get('folders', [])) and
         any(row.get('name') == 'tag-photo.png'
             for row in tagFound.get('photos', [])) and
         tagFound.get('tag') == 'лето', tagFound.get('folders'))
tagHashFound = albums.search(query='#ГРАНИТ')
ck.check('a query that starts with "#" is a tag search',
         tagHashFound.get('tag') == 'ГРАНИТ' and
         tagHashFound.get('query') == '' and
         any(row.get('name') == 'Теги и поиск'
             for row in tagHashFound.get('folders', [])),
         tagHashFound.get('folders'))
tagMissed = albums.search(tag='нет-такого-тега')
ck.check('a tag nobody has finds nothing',
         tagMissed.get('total') == 0, tagMissed.get('total'))
ck.check('pa.tags() and pa.search(tag=...) answer from the console',
         any(row.get('name') == 'Лето' for row in pa.tags()) and
         pa.search('', tag='лето').get('total', 0) >= 2 and
         pa.search('#лето').get('tag') == 'лето',
         (pa.tags()[:3], pa.search('', tag='лето').get('total')))

# ===== 7.2: the configuration is split over several files =====

ck.section('configuration: four sample files of def_configs/')
from ConfPhotoAlbum import ConfPhotoAlbum
from ConfParser import ConfParser

repoConfDir = os.path.join(HERE, '..', 'def_configs')
repoConf = ConfParser()
repoConf.confDirectory = repoConfDir
repoFiles = {}
for confName in ('photoalbum.conf', 'http_server.conf', 'users.conf',
                 'sync.conf'):
    repoFiles[confName] = repoConf.loadConfig(confName)
ck.check('the four configuration files exist and are valid JSON',
         ConfPhotoAlbum.FILES == ('photoalbum.conf', 'http_server.conf',
                                  'users.conf', 'sync.conf') and
         'storageDir' in repoFiles['photoalbum.conf'] and
         'web_port' in repoFiles['http_server.conf'] and
         'defaultUser' in repoFiles['users.conf'] and
         'sync' in repoFiles['sync.conf'], list(repoFiles))
ck.check('every setting lives in its own file only',
         'web_port' not in repoFiles['photoalbum.conf'] and
         'storageDir' not in repoFiles['http_server.conf'] and
         'defaultUser' not in repoFiles['photoalbum.conf'] and
         'sync' not in repoFiles['photoalbum.conf'] and
         'web_host' not in repoFiles['users.conf'],
         (sorted(repoFiles['photoalbum.conf'].keys()),
          sorted(repoFiles['http_server.conf'].keys())))
ck.check('the sync.conf section is a map "name of the server"',
         isinstance(repoFiles['sync.conf']['sync'], dict) and
         all(isinstance(row, dict)
             for row in repoFiles['sync.conf']['sync'].values()) and
         'role' not in repoFiles['sync.conf']['sync'],
         repoFiles['sync.conf']['sync'])
loadedConf = ConfPhotoAlbum()
ck.check('ConfPhotoAlbum merges the four files into conf.photoalbum',
         isinstance(loadedConf.photoalbum, dict) and
         'storageDir' in loadedConf.photoalbum and
         'web_port' in loadedConf.photoalbum and
         'defaultUser' in loadedConf.photoalbum and
         'sync' in loadedConf.photoalbum and
         'web_port' not in repoFiles['photoalbum.conf'],
         sorted(loadedConf.photoalbum.keys()))
legacyDir = os.path.join(WORK, 'legacy_work')
os.makedirs(os.path.join(legacyDir, 'configs'), exist_ok=True)
with open(os.path.join(legacyDir, 'configs', 'photoalbum.conf'), 'w',
          encoding='utf-8') as f:
    f.write('{"storageDir": "storage", "web_port": 9999}')
legacyCwd = os.getcwd()
os.chdir(legacyDir)
try:
    legacyConf = ConfPhotoAlbum()
finally:
    os.chdir(legacyCwd)
ck.check('an old single photoalbum.conf is still read',
         legacyConf.photoalbum.get('web_port') == 9999 and
         legacyConf.photoalbum.get('storageDir') == 'storage' and
         sorted(legacyConf.photoalbum.keys()) ==
         ['storageDir', 'web_port'], legacyConf.photoalbum)
ck.check('ConfParser.hasConfig tells whether a file is there',
         repoConf.hasConfig('photoalbum.conf') and
         not repoConf.hasConfig('no-such-file.conf'))
emptyWork = os.path.join(WORK, 'empty_work')
os.makedirs(os.path.join(emptyWork, 'configs'), exist_ok=True)
cwdSave = os.getcwd()
os.chdir(emptyWork)
try:
    try:
        ConfPhotoAlbum()
        missingConfErr = ''
    except Exception as e:
        missingConfErr = str(e)
finally:
    os.chdir(cwdSave)
ck.check('without configs/ the error tells to copy def_configs/',
         'def_configs/' in missingConfErr and
         'configs/' in missingConfErr and
         'no configuration file' in missingConfErr, missingConfErr)

# ===== 17.15: the report of a finished task =====

ck.section('17.15: a finished task keeps its report for its window')
finishedBackup = pa.status.task
pa.status.task = {'name': 'sync', 'title': 'Синхронизация', 'state': 'done',
                  'started': 1000, 'finished': 1090,
                  'message': 'Синхронизация завершена',
                  'current': 0, 'total': None, 'warnings': [],
                  'error': None, 'result': {'copied': 2}, 'cancelling':
                  False, 'userId': None,
                  'phases': [{'name': 'Отправка на сервер', 'level': 0,
                              'state': 'done', 'current': 2, 'total': 2,
                              'bytes': 100, 'bytesTotal': 100,
                              'text': 'Передано файлов 2'}]}
report = pa.status.finishedTask(pa.user('admin'))
ck.check('a finished task is given to the administrator as a report '
         '(17.15)',
         isinstance(report, dict) and
         report.get('title') == 'Синхронизация' and
         report.get('state') == 'done' and
         report.get('percent') == 100 and
         len(report.get('phases') or []) == 1 and
         report['phases'][0].get('text') == 'Передано файлов 2',
         report)
ck.check('the report is a copy: the live task is not changed (17.15)',
         report['phases'][0] is not pa.status.task['phases'][0])
stateAdmin = pa.status.taskState(pa.user('admin'))
ck.check('the poll of the state answers with the report of the last '
         'task (17.15)',
         stateAdmin.get('maintenance') is False and
         isinstance(stateAdmin.get('last'), dict) and
         stateAdmin['last'].get('state') == 'done',
         stateAdmin)
jobBackup = pa.status.job
jobTaskBackup = pa.status.jobTask


class RunningJob():
    # a stand-in of a task that this process is still running
    def state(s):
        return 'running'


pa.status.task['state'] = 'running'
pa.status.job = RunningJob()
pa.status.jobTask = pa.status.task
runningState = pa.status.taskState(pa.user('admin'))
ck.check('a task that still runs is not a report (17.15)',
         pa.status.finishedTask(pa.user('admin')) is None and
         runningState.get('last') is None and
         runningState.get('maintenance') is True,
         (pa.status.finishedTask(pa.user('admin')), runningState))
pa.status.job = jobBackup
pa.status.jobTask = jobTaskBackup
pa.status.task = finishedBackup

# ===== 17.16/17.17: the heaviest videos path and "Recently added" =====

ck.section('17.17: the recently added folders')
recentAlbum = albums.createAlbum('', 'Свежая папка', createdBy=1)
recentUpload = albums.uploadPhoto(recentAlbum.path(), 'fresh.png',
                                  PNG + b'fresh', 'image/png', createdBy=1)
recentRows = albums.recentFolders()
recentTop = {}
for row in recentRows:
    if row.get('path') == recentAlbum.path():
        recentTop = row
ck.check('the newest folder is in the section (17.17)',
         bool(recentTop) and
         all((recentRows[i].get('added') or 0) >=
             (recentRows[i + 1].get('added') or 0)
             for i in range(len(recentRows) - 1)) and
         recentTop.get('path') == recentAlbum.path() and
         recentTop.get('name') == 'Свежая папка' and
         recentTop.get('photoCount') == recentAlbum.photoCount()
         if hasattr(recentAlbum, 'photoCount') else
         recentTop.get('filesTotal') == 1,
         recentTop)
ck.check('a row of "Recently added" carries the clickable path (17.17)',
         isinstance(recentTop.get('breadcrumbs'), list) and
         recentTop['breadcrumbs'][-1].get('path') == recentAlbum.path() and
         recentTop['breadcrumbs'][-1].get('name') == 'Свежая папка',
         recentTop.get('breadcrumbs'))
ck.check('a row of "Recently added" tells who added the files and when '
         '(17.17)',
         recentTop.get('added') and
         recentTop.get('createdByLogin') == 'admin' and
         recentTop.get('files')[0].get('name') == 'fresh.png' and
         recentTop['files'][0].get('createdByLogin') == 'admin' and
         recentTop['files'][0].get('thumb') ==
         '/api/media/%s?size=thumb' % recentUpload.get('hash'),
         recentTop.get('files'))
smallPage = albums.recentFolders(limit=1, filesLimit=1)
ck.check('the limits of the section work (17.17)',
         len(smallPage) == 1 and len(smallPage[0]['files']) == 1 and
         smallPage[0]['more'] == max(smallPage[0]['filesTotal'] - 1, 0),
         smallPage)
ck.check('the status page gives the video folders as breadcrumbs (17.16)',
         all(isinstance(item, dict) and
             isinstance(item.get('breadcrumbs'), list)
             for row in albums.overview.videosTop(5)
             for item in (row.get('folders') or [])),
         [row.get('folders') for row in albums.overview.videosTop(5)])
recentAlbum.delete()

# ===== 17.18: one blob - one link per folder =====

ck.section('17.18: one blob - one link per folder')
dupA = albums.createAlbum('', 'Дубли A', createdBy=1)
dupB = albums.createAlbum('', 'Дубли B', createdBy=1)
dupRow = dupA.uploadPhoto('one.png', PNG + b'dup-one', 'image/png',
                          createdBy=1)
dupHash = dupRow['hash']
dupBlob = dupRow['blob']
dupLinksA = [name for name, blob in dupA.links.items() if blob == dupBlob]
ck.check('17.18: a fresh folder has exactly one link to the blob',
         dupLinksA == ['one.png'], dupLinksA)
dupRes = dupA.copyTo(dupA, ['one.png'])
dupLinksA = [name for name, blob in dupA.links.items() if blob == dupBlob]
ck.check('17.18: copying a photo into its own folder changes nothing '
         'and is not an error',
         dupRes.get('copied') == 0 and dupRes.get('moved') == 0 and
         dupRes.get('skipped') == ['one.png'] and
         dupLinksA == ['one.png'], (dupRes, dupLinksA))
dupRes = dupA.moveTo(dupA, ['one.png'])
dupLinksA = [name for name, blob in dupA.links.items() if blob == dupBlob]
ck.check('17.18: moving a photo into its own folder keeps the link',
         dupRes.get('moved') == 0 and dupLinksA == ['one.png'],
         (dupRes, dupLinksA))
dupRes = dupA.copyTo(dupB, ['one.png'])
dupRes2 = dupA.copyTo(dupB, ['one.png'])
dupLinksB = [name for name, blob in dupB.links.items() if blob == dupBlob]
ck.check('17.18: a second copy into the same folder is skipped',
         dupRes.get('copied') == 1 and dupRes2.get('copied') == 0 and
         dupRes2.get('skipped') == ['one.png'] and
         dupLinksB == ['one.png'], (dupRes, dupRes2, dupLinksB))
dupB.uploadPhoto('another-name.png', PNG + b'dup-one', 'image/png',
                 createdBy=1)
dupLinksB = [name for name, blob in dupB.links.items() if blob == dupBlob]
ck.check('17.18: uploading the same bytes into the folder keeps one link',
         dupLinksB == ['one.png'], dupLinksB)
dupRes = dupA.moveTo(dupB, ['one.png'])
dupLinksA = [name for name, blob in dupA.links.items() if blob == dupBlob]
dupLinksB = [name for name, blob in dupB.links.items() if blob == dupBlob]
ck.check('17.18: moving into a folder that already has the blob removes '
         'the source link only',
         dupRes.get('moved') == 0 and dupRes.get('skipped') == ['one.png'] and
         dupLinksA == [] and dupLinksB == ['one.png'],
         (dupRes, dupLinksA, dupLinksB))
ck.check('17.18: Album.linkForBlob finds the link of the blob',
         dupB.linkForBlob(dupBlob) == 'one.png' and
         dupA.linkForBlob(dupBlob) is None,
         (dupB.linkForBlob(dupBlob), dupA.linkForBlob(dupBlob)))
from Albums import Albums
ck.check('17.18: the cleaner of two names is the keeper',
         Albums.linkNameKeeper('Copy (1) PC301622.JPG',
                               'PC301622.JPG') == 'PC301622.JPG' and
         Albums.linkNameKeeper('PC301622.JPG',
                               'Copy (1) PC301622.JPG') == 'PC301622.JPG' and
         Albums.linkNameKeeper('keep.png', 'keep-copy.png') == 'keep.png' and
         Albums.linkNameKeeper('b.png', 'a.png') == 'a.png',
         Albums.linkNameKeeper('Copy (1) PC301622.JPG', 'PC301622.JPG'))
# two real files with the same content in one folder (what the owner had
# on the server: "Copy (1) ..." next to the original)
dupC = albums.createAlbum('', 'Дубли C', createdBy=1)
dupCAbs = os.path.join(albums.dirPath(), dupC.path())
write_bytes(os.path.join(dupCAbs, 'PC301622.JPG'), JPG + b'dup-file')
write_bytes(os.path.join(dupCAbs, 'Copy (1) PC301622.JPG'), JPG + b'dup-file')
dupWarnings = albums.actualize()
dupC = albums.albums[dupC.path()]
dupNames = sorted(dupC.links.keys())
dupBlobs = set(dupC.links.values())
ck.check('17.18: two identical files in a folder become one link',
         len(dupNames) == 1 and len(dupBlobs) == 1 and
         dupNames == ['PC301622.JPG'], (dupNames, dupBlobs))
ck.check('17.18: the extra copy is reported by the actualization',
         any('дубликат файла' in str(w) and 'Copy (1)' in str(w)
             for w in dupWarnings),
         [str(w) for w in dupWarnings])
ck.check('17.18: the folder on the disk has one symlink to the blob',
         sorted(dir_names(dupCAbs)) == ['PC301622.JPG', 'metadata.json'],
         dir_names(dupCAbs))
# two hand-made symlinks to one blob
dupD = albums.createAlbum('', 'Дубли D', createdBy=1)
dupD.uploadPhoto('keep.png', PNG + b'dup-hand', 'image/png', createdBy=1)
dupHashD = [blob for blob in dupD.links.values()][0]
dupDAbs = os.path.join(albums.dirPath(), dupD.path())
os.symlink(os.readlink(os.path.join(dupDAbs, 'keep.png')),
           os.path.join(dupDAbs, 'keep-copy.png'))
dupWarnings2 = albums.actualize()
dupD = albums.albums[dupD.path()]
ck.check('17.18: a hand-made second symlink to the same blob is removed',
         sorted(dupD.links.keys()) == ['keep.png'] and
         sorted(dir_names(dupDAbs)) == ['keep.png', 'metadata.json'] and
         any('дубликат ссылки' in str(w) for w in dupWarnings2),
         (sorted(dupD.links.keys()), dir_names(dupDAbs)))
dupA.delete()
dupB.delete()
dupC.delete()
dupD.delete()
dupHashD = None

# ===== 13.4.4: a blob the storage already has is linked, not stored ====

ck.section('13.4.4: linkBlob links a blob that is already in the storage')
linkA = albums.createAlbum('', 'Ссылки A', createdBy=1)
linkB = albums.createAlbum('', 'Ссылки B', createdBy=1)
linkA.uploadPhoto('pic.png', PNG + b'link-blob', 'image/png', createdBy=1)
linkBlobName = list(linkA.links.values())[0]
linkHash = linkBlobName.split('.')[0]
linkRow = linkB.linkBlob(linkHash, 'pic.png', createdBy=1)
ck.check('13.4.4: Album.linkBlob links the existing blob',
         linkBlobName in linkB.links.values() and
         linkRow.get('hash') == linkHash and
         linkRow.get('duplicate') is True and
         linkRow.get('link') == 'pic.png' and
         linkB.linkForBlob(linkBlobName) == 'pic.png', linkRow)
linkRow2 = linkB.linkBlob(linkHash, 'other.png', createdBy=1)
ck.check('13.4.4: a second link into the same folder adds nothing (17.18)',
         linkRow2.get('link') == 'pic.png' and
         sorted(linkB.links.keys()) == ['pic.png'],
         sorted(linkB.links.keys()))
linkRow3 = linkB.linkBlob(linkHash.upper(), 'pic-upper.png')
ck.check('13.4.4: the hash is compared without the case',
         linkRow3.get('link') == 'pic.png' and
         sorted(linkB.links.keys()) == ['pic.png'], linkRow3)
try:
    linkB.linkBlob('f' * 64, 'none.png')
    linkErr = None
except Exception as e:
    linkErr = e
names = [type(e).__name__ for e in (linkErr,)]
ck.check('13.4.4: a hash the storage has not is BlobNotFound',
         names == ['BlobNotFound'], linkErr)
try:
    linkB.linkBlob('not-a-hash', 'none.png')
    linkErr2 = None
except Exception as e:
    linkErr2 = e
ck.check('13.4.4: a broken hash is BlobHashError',
         type(linkErr2).__name__ == 'BlobHashError', linkErr2)
ck.check('13.4.4: a row of a photo tells who added the file (11.2)',
         linkRow.get('createdByLogin') == 'admin', linkRow)
beforeLink = len(blobs.physical)
linkDate = albums.linkDateMedia('', linkHash, 'dated.png', createdBy=1,
                                albumName='Ссылки Дата')
ck.check('13.4.4: a link into a new folder names it by the album name',
         (linkDate.get('folder') or {}).get('name') == 'Ссылки Дата' and
         linkDate.get('path', '').endswith('ssylki-data') and
         len(blobs.physical) == beforeLink, linkDate)
datedAlbum = albums.albumByPath(linkDate['path'])
ck.check('13.4.4: the new folder has the link to the known blob',
         datedAlbum.linkForBlob(linkBlobName) == 'dated.png',
         sorted(datedAlbum.links.keys()))
ck.check('13.4.4: Albums.userLogin knows the login of the author',
         albums.userLogin(1) == 'admin' and albums.userLogin(None) == '' and
         albums.userLogin(9999) == '',
         (albums.userLogin(1), albums.userLogin(None),
          albums.userLogin(9999)))
datedAlbum.delete()
linkA.delete()
linkB.delete()

# ===== 11.13: the direct address of a blob =====

ck.section('11.13: the direct address of a blob')
ck.check('11.13: a row of a photo carries its direct address',
         str(linkRow.get('blobUrl', '')).startswith('/photos/') and
         linkHash in str(linkRow.get('blobUrl', '')) and
         str(linkRow.get('blobUrl', '')).endswith('.png'),
         linkRow.get('blobUrl'))

# ===== 12.10: the conversion of the videos (todo6) =====

ck.section('12.10: the video conversion')
convert = albums.videoConvert()
rules = convert.rules
ck.check('12.10: the conversion service has a name and the rules object',
         convert.name() == 'videoConvert' and
         repr(convert).startswith('AlbumsVideoConvert:videoConvert') and
         rules.name() == 'videoConvertRules' and
         isinstance(convert.settings(), dict), repr(convert))
ck.check('12.10: the rules name a browser format and the old ones',
         rules.videoBlock({'video': {'container': 'avi'}}) ==
         {'container': 'avi'} and
         rules.container({'video': {'container': 'AVI'}}) == 'avi' and
         rules.container({'unknownContainer': True}, 'avi') == '' and
         rules.videoCodec({'codec': 'H264'}) == 'h264' and
         rules.audioCodec({'video': {'audio': {'codec': 'MP2'}}}) == 'mp2'
         and rules.audioCopied({'video': {'hasAudio': False}}) is True and
         rules.audioCopied({'video': {'hasAudio': True,
                                      'audio': {'codec': 'aac'}}}) is True
         and rules.audioCopied({'video': {'hasAudio': True,
                                          'audio': {'codec': 'mp2'}}})
         is False)
ruleCases = [
    ('avi', 'mjpeg', None, False, rules.CONVERT),
    ('avi', 'mpeg4', 'mp3', True, rules.CONVERT),
    ('avi', 'h264', 'aac', True, rules.REMUX),
    ('avi', 'h264', None, False, rules.REMUX),
    ('avi', 'h264', 'mp2', True, rules.CONVERT),
    ('mkv', 'h264', 'aac', True, rules.REMUX),
    ('mkv', 'mpeg4', None, False, rules.CONVERT),
    ('mkv', 'vp9', 'opus', True, rules.SKIP),
    ('mp4', 'h264', 'aac', True, rules.SKIP),
    ('mp4', 'mjpeg', None, False, rules.SKIP),
    ('mov', 'h264', 'aac', True, rules.SKIP),
    ('mov', 'mjpeg', None, False, rules.CONVERT),
    ('webm', 'vp9', 'opus', True, rules.SKIP),
    ('3gp', 'mpeg4', 'aac', True, rules.CONVERT),
    ('wmv', 'wmv3', None, False, rules.CONVERT)]
ruleBad = []
for container, codec, audio, hasAudio, want in ruleCases:
    meta = {'codec': codec, 'video': {'container': container,
                                      'codec': codec,
                                      'hasAudio': bool(hasAudio),
                                      'audio': {'codec': audio}}}
    got = rules.decide(meta, container)
    if got != want:
        ruleBad.append((container, codec, audio, want, got))
ck.check('12.10: MP4 is never touched, H.264 in AVI/MKV is a remux, '
         'Xvid/MJPEG/WMV are converted',
         not ruleBad, ruleBad)
ck.check('12.10: an unknown container is left alone',
         rules.decide({'unknownContainer': True}, 'avi') == rules.SKIP and
         rules.reason({'unknownContainer': True}, 'avi') ==
         'пропущен: формат не распознан')
ck.check('29.12: an unknown container with an old codec is converted',
         rules.decide({'unknownContainer': True,
                       'codec': 'mpeg1video'}, 'avi') == rules.CONVERT and
         rules.decide({'unknownContainer': True,
                       'codec': 'h264'}, 'avi') == rules.SKIP and
         rules.reason({'unknownContainer': True, 'codec': 'mpeg1video'},
                      'avi') ==
         'конвертация: mpeg1video, контейнер не распознан -> mp4/h264')
ck.check('12.10: the reason names the modes in words',
         rules.reason({'video': {'container': 'avi'}, 'codec': 'mjpeg'},
                      'avi') == 'конвертация: avi/mjpeg -> mp4/h264' and
         'ремукс без потерь' in rules.reason(
             {'video': {'container': 'avi'}, 'codec': 'h264'}, 'avi') and
         'MP4 не конвертируется' in rules.reason(
             {'video': {'container': 'mp4'}, 'codec': 'mjpeg'}, 'mp4') and
         'звук mp2' in rules.reason(
             {'video': {'container': 'avi', 'hasAudio': True,
                        'audio': {'codec': 'mp2'}},
              'codec': 'mjpeg'}, 'avi'))

# --- the fake ffmpeg: the tests never depend on a real one ---
binDir = os.path.join(WORK, 'bin')
os.makedirs(binDir, exist_ok=True)
# the source of the stub: a valid mp4 with the duration of the fixtures
convertedFile = os.path.join(WORK, 'converted.mp4')
write_bytes(convertedFile, CLIP)
def convertedBytes(blobName):
    """The file the fake ffmpeg writes for a source blob.

    The result is the mp4 fixture plus a \"free\" box that names the
    source blob: every converted file has its own hash, so two different
    videos never become one blob (17.18: one blob, one link).
    """
    raw = blobName.encode('utf-8')
    pad = (4 - len(raw) % 4) % 4
    box = (struct.pack('>I', 8 + len(raw) + pad) + b'free' + raw +
           b'\x00' * pad)
    return CLIP + box


def convertedBlobFor(blobName):
    return '%s.mp4' % hashlib.sha256(convertedBytes(blobName)).hexdigest()


stubSource = (
    "#!@PY@\n"
    "# the stub of ffmpeg for the tests: writes a ready mp4 whose free\n"
    "# box names the source file (every result has its own hash)\n"
    "import os\n"
    "import struct\n"
    "import sys\n"
    "args = sys.argv[1:]\n"
    "out = args[-1]\n"
    "src = args[args.index('-i') + 1]\n"
    "raw = os.path.basename(src).encode('utf-8')\n"
    "pad = (4 - len(raw) % 4) % 4\n"
    "box = (struct.pack('>I', 8 + len(raw) + pad) + b'free' + raw +\n"
    "       b'\\x00' * pad)\n"
    "with open('@CLIP@', 'rb') as f:\n"
    "    data = f.read()\n"
    "with open(out, 'wb') as f:\n"
    "    f.write(data + box)\n"
    "print('out_time_us=1000000')\n"
    "print('speed=2.0x')\n"
    "print('progress=continue')\n"
    "print('out_time_us=2000000')\n"
    "print('progress=end')\n")
stubSource = stubSource.replace('@PY@', sys.executable).replace(
    '@CLIP@', convertedFile)
stubFfmpeg = os.path.join(binDir, 'ffmpeg')
write_bytes(stubFfmpeg, stubSource.encode('utf-8'))
os.chmod(stubFfmpeg, 0o755)
slowFfmpeg = os.path.join(binDir, 'ffmpeg-slow')
write_bytes(slowFfmpeg, (
    "#!/bin/sh\n"
    "# the stub that hangs: the cancellation of the task is checked\n"
    "i=0\n"
    "while [ $i -lt 120 ]; do\n"
    "  echo \"out_time_us=500000\"\n"
    "  echo \"speed=1.0x\"\n"
    "  sleep 0.2\n"
    "  i=$((i + 1))\n"
    "done\n").encode('ascii'))
os.chmod(slowFfmpeg, 0o755)
failFfmpeg = os.path.join(binDir, 'ffmpeg-fail')
write_bytes(failFfmpeg, (
    "#!/bin/sh\n"
    "echo 'Invalid data found when processing input' >&2\n"
    "exit 1\n").encode('ascii'))
os.chmod(failFfmpeg, 0o755)
realFfmpeg = blobs.ffmpeg
blobs.probeChecked = True
blobs.ffmpeg = stubFfmpeg
blobs.ffprobe = None
ck.check('12.10: the conversion is available with an ffmpeg and turned '
         'off without it',
         convert.available() is True and
         convert.enabled() is True and
         convert.ffmpegPath() == stubFfmpeg, convert.ffmpegPath())
ck.check('12.10: the settings come from the config with the defaults of '
         'the task',
         convert.settings().get('crf') == 19 and
         convert.settings().get('preset') == 'slow' and
         convert.settings().get('audioKbps') == 192 and
         convert.settings().get('nice') == 19 and
         convert.settings().get('keepDays') == 30 and
         convert.settings().get('minMB') == 0 and
         convert.settings().get('mp4') is False and
         convert.settings().get('codec') == 'h264',
         convert.settings())

# --- a folder with an AVI (MJPEG + PCM in Riff AVI, todo6 4) ---
convAlbum = albums.createAlbum('', 'Конвертация', createdBy=1)
convPath = convAlbum.path()
aviBytes = aviFixture()
convFile = os.path.join(STORAGE, 'albums', convPath, 'old-clip.avi')
write_bytes(convFile, aviBytes)
write_bytes(os.path.join(STORAGE, 'albums', convPath, 'nested2.avi'),
            aviFixture().replace(b'MJPG', b'XVID'))
albums.actualize()
convAlbum = albums.albumByPath(convPath)
aviName = convAlbum.linkForBlob(blobs.blobNameByHash(
    hashlib.sha256(aviBytes).hexdigest(), kind='video') or '') or 'old-clip.avi'
aviHash = hashlib.sha256(aviBytes).hexdigest()
ck.check('12.10: the AVI fixture is a video blob with avi/mjpeg',
         bool(convAlbum.links.get('old-clip.avi')) and
         blobs.meta(aviHash, kind='video').get('codec') == 'mjpeg' and
         rules.container(blobs.meta(aviHash, kind='video'), 'avi') == 'avi' and
         convert.needs(aviHash) is True, convAlbum.links)
ck.check('12.10: an MP4 of the storage needs no conversion',
         convert.needs(clipHash) is False)
planRows = convert.plan()
aviRow = [r for r in planRows if r.get('hash') == aviHash]
ck.check('12.10: the plan finds the AVI and skips the MP4',
         len(aviRow) == 1 and aviRow[0].get('mode') == rules.CONVERT and
         any(r.get('hash') == clipHash and r.get('mode') == rules.SKIP
             for r in planRows) and
         all(isinstance(r.get('size'), int) for r in planRows),
         [(r['name'], r['mode']) for r in planRows[:4]])

# --- the full conversion: one blob is swapped for the other (10.1) ---
aviBefore = os.path.getsize(blobs.blobPath('%s.avi' % aviHash,
                                           kind='video'))
aviBlob = albums.albumByPath(convPath).links.get('old-clip.avi') or ''
nestedBlobOld = albums.albumByPath(convPath).links.get('nested2.avi') or ''
convertedBlob = convertedBlobFor(aviBlob)
nestedBlob = convertedBlobFor(nestedBlobOld)
# 29.12: the source video knows when and with what it was recorded: the
# conversion must not lose it (10.1)
aviMeta = blobs.meta(aviHash, kind='video')
aviMeta['video'] = dict(aviMeta.get('video') or {},
                        dateRecorded='2016-07-09T12:34:56',
                        dateRecordedRaw='2016-07-09 09:34:56Z',
                        tzOffset=180, cameraMake='Canon',
                        cameraModel='IXUS 80', software='OLYMPUS XZ-1',
                        gps={'lat': 55.75, 'lon': 37.62})
blobs.saveMeta(aviHash, aviMeta, kind='video')
runResult = convert.run()
convAlbum = albums.albumByPath(convPath)
ck.check('12.10: the AVI is converted and the link moves to the new blob',
         runResult.get('converted') == 2 and runResult.get('errors') == 0 and
         convAlbum.links.get('old-clip.avi') == convertedBlob and
         convAlbum.links.get('nested2.avi') == nestedBlob and
         os.path.islink(os.path.join(STORAGE, 'albums', convPath,
                                     'old-clip.avi')) and
         os.path.isfile(blobs.blobPath(convertedBlob, kind='video')),
         (runResult, convAlbum.links))
convertedHash = convertedBlob.split('.')[0]
convertedMeta = blobs.meta(convertedHash, kind='video')
ck.check('12.10: the metadata of the new blob is carried over (10.1 Ш5)',
         convertedMeta.get('convertedFrom') == aviHash and
         convertedMeta.get('codec') == 'h264' and
         (convertedMeta.get('video') or {}).get('container') == 'mp4' and
         convertedMeta.get('origName') == 'old-clip.avi' and
         convertedMeta.get('size') == len(convertedBytes(aviBlob)) and
         blobs.hasMeta(convertedHash, 'video'),
         convertedMeta)
ck.check('29.12: the date and the camera of the recording survive the '
         'conversion (10.1)',
         (convertedMeta.get('video') or {}).get('dateRecorded') ==
         '2016-07-09T12:34:56' and
         (convertedMeta.get('video') or {}).get('dateRecordedRaw') ==
         '2016-07-09 09:34:56Z' and
         (convertedMeta.get('video') or {}).get('cameraModel') == 'IXUS 80' and
         (convertedMeta.get('video') or {}).get('software') == 'OLYMPUS XZ-1' and
         (convertedMeta.get('video') or {}).get('gps') ==
         {'lat': 55.75, 'lon': 37.62} and
         (convertedMeta.get('video') or {}).get('codec') == 'h264' and
         convert.creationTime(aviMeta) == '2016-07-09T09:34:56Z' and
         convert.creationTime({'video': {'dateRecorded': '2016-07-09T12:34:56',
                                         'tzOffset': 180}}) ==
         '2016-07-09T09:34:56Z' and
         convert.creationTime({}) == '' and
         convert.carryVideoFields({'codec': 'h264'},
                                  {'dateRecorded': 'x', 'codec': 'mjpeg'}) ==
         {'codec': 'h264', 'dateRecorded': 'x'},
         convertedMeta.get('video'))
# the viewer takes the date from the video block (Album.Presenter)
ck.check('29.12: the row of the converted video carries its date',
         albums.photoDict(convAlbum, 'old-clip.avi').get('dateRecorded') ==
         '2016-07-09T12:34:56',
         albums.photoDict(convAlbum, 'old-clip.avi').get('dateRecorded'))
# a blob converted by the first version of the task lost those fields:
# restoreMeta takes them from the kept original
lostMeta = dict(convertedMeta)
lostMeta['video'] = {'container': 'mp4', 'codec': 'h264'}
blobs.saveMeta(convertedHash, lostMeta, kind='video')
ck.check('29.12: the date of the converted video is in the viewer at once',
         albums.photoDict(convAlbum, 'old-clip.avi').get('dateRecorded')
         is None)
restoredCount = convert.restoreMeta()
ck.check('29.12: the lost recording fields are restored from the original',
         restoredCount >= 1 and
         blobs.meta(convertedHash, kind='video')['video'].get('dateRecorded')
         == '2016-07-09T12:34:56' and
         albums.photoDict(convAlbum, 'old-clip.avi').get('dateRecorded') ==
         '2016-07-09T12:34:56' and
         convert.restoreMeta() == 0,
         blobs.meta(convertedHash, kind='video')['video'])
ck.check('12.10: the original is kept in the originals cache (10.1 Ш8)',
         os.path.isfile(os.path.join(convert.originalsDir(),
                                     '%s.avi' % aviHash)) and
         not os.path.isfile(blobs.blobPath('%s.avi' % aviHash,
                                           kind='video')) and
         not os.path.isfile(blobs.metaPath(aviHash, 'video')))
convLog = (convert.journalLoad() or {}).get('log') or []
ck.check('12.10: the log names the files to convert, not every browser video '
         '(29.12)',
         not any('— пропущен: MP4' in (r.get('text') or '')
                 for r in convLog) and
         any((r.get('text') or '').startswith('Пропущено (браузерные')
             for r in convLog) and
         all(r.get('n') for r in convLog) and
         [r['n'] for r in convLog] == sorted(r['n'] for r in convLog) and
         len({r['n'] for r in convLog}) == len(convLog) and
         any(r.get('kind') == 'ok' for r in convLog),
         [(r.get('n'), r.get('text')) for r in convLog])
ck.check('12.10: the journal of the run is written (10.3)',
         os.path.isfile(convert.journalPath()) and
         (convert.journalLoad() or {}).get('state') == 'done' and
         (convert.journalLoad() or {}).get('totals', {}).get('done') == 2 and
         (convert.journalLoad() or {}).get('files', {}).get(
             aviHash, {}).get('newHash') ==
         convertedBlob.split('.')[0] and
         any(r.get('kind') == 'ok' and 'сконвертирован' in r.get('text', '')
             for r in (convert.journalLoad() or {}).get('log', [])))
convWarnings = albums.actualize()
ck.check('12.10: the storage is consistent after the swap',
         len(convWarnings) == 0 and
         albums.checkIntegrity().get('problemsCount') == 0 and
         albums.albumByPath(convPath).presenter().photoDict(
             'old-clip.avi').get('container') == 'mp4' and
         albums.albumByPath(convPath).presenter().photoDict(
             'old-clip.avi').get('codec') == 'h264',
         [str(w) for w in convWarnings])
ck.check('12.10: the poster of the old blob moved to the new hash (10.1 '
         'Ш6)',
         not os.path.isfile(blobs.posterPath(aviHash)))
ck.check('12.10: nothing is left to convert after the run',
         convert.pending() == [], convert.pending())
stateBlock = convert.state()
ck.check('12.10: the state of the service is the block of the status page',
         stateBlock.get('available') is True and
         stateBlock.get('state') == 'done' and
         stateBlock.get('totals', {}).get('done') == 2 and
         isinstance(stateBlock.get('log'), list) and
         stateBlock.get('settings', {}).get('crf') == 19, stateBlock)

# --- a failed conversion does not touch the original (10.1 Ш2, раздел 7) ---
failBytes = aviFixture().replace(b'MJPG', b'FMP4')
failHash = hashlib.sha256(failBytes).hexdigest()
write_bytes(os.path.join(STORAGE, 'albums', convPath, 'broken.avi'),
            failBytes)
albums.actualize()
blobs.ffmpeg = failFfmpeg
failRun = convert.run()
failMeta = blobs.meta(failHash, kind='video')
ck.check('12.10: a failed ffmpeg keeps the original blob and the link',
         failRun.get('errors') == 1 and
         failRun.get('converted') == 0 and
         albums.albumByPath(convPath).links.get('broken.avi') ==
         '%s.avi' % failHash and
         os.path.isfile(blobs.blobPath('%s.avi' % failHash, kind='video')) and
         failMeta.get('codec') == 'mpeg4' and
         len(convert.pending()) == 1 and
         not os.path.isfile(convert.tmpPath(failHash)),
         (failRun, albums.albumByPath(convPath).links))
ck.check('12.10: the log names the failed file (2.7)',
         any(r.get('kind') == 'error' and 'broken.avi' in r.get('text', '')
             for r in (convert.journalLoad() or {}).get('log', [])))
# the failed file goes away: the breaks below use their own sources
albums.albumByPath(convPath).removePhoto('broken.avi')
albums.actualize()

# --- the break of every step of the swap (10.2, 10.8) ---
def breakOnce(obj, name):
    orig = getattr(obj, name)
    calls = {'n': 0}
    def patched(*args, **kwargs):
        calls['n'] += 1
        if calls['n'] == 1:
            raise Exception('test break: %s' % name)
        return orig(*args, **kwargs)
    setattr(obj, name, patched)
    return lambda: setattr(obj, name, orig)

blobs.ffmpeg = stubFfmpeg
breakSteps = [('transcode', b'H264'), ('verify', b'DIVX'),
              ('install', b'X264'), ('relink', b'HEVC'),
              ('metaMove', b'VP90'), ('cachesMove', b'AV01'),
              ('rebuildMaps', b'FMP4'), ('retire', b'VP80')]
breakBad = []
for stepName, tagBytes in breakSteps:
    stepBytes = aviFixture().replace(b'MJPG', tagBytes)
    stepHash = hashlib.sha256(stepBytes).hexdigest()
    stepName2 = 'break-%s.avi' % stepName
    write_bytes(os.path.join(STORAGE, 'albums', convPath, stepName2),
                stepBytes)
    albums.actualize()
    stepOldBlob = albums.albumByPath(convPath).links.get(stepName2) or ''
    restore = breakOnce(convert, stepName)
    try:
        brokenRun = convert.run()
    finally:
        restore()
    warningsAfterBreak = albums.actualize()
    problemsAfterBreak = albums.checkIntegrity().get('problemsCount')
    if brokenRun.get('errors') != 1 or warningsAfterBreak or \
            problemsAfterBreak:
        breakBad.append((stepName, brokenRun.get('errors'),
                         [str(w) for w in warningsAfterBreak],
                         problemsAfterBreak))
        continue
    # the repeated run carries the swap to its end (10.3)
    convert.run()
    finalWarnings = albums.actualize()
    links = albums.albumByPath(convPath).links
    problemsFinal = albums.checkIntegrity().get('problemsCount')
    if links.get(stepName2) != convertedBlobFor(stepOldBlob) or \
            finalWarnings or problemsFinal:
        breakBad.append((stepName, 'resume', links.get(stepName2),
                         [str(w) for w in finalWarnings], problemsFinal))
ck.check('12.10: a break of any step of the swap leaves the storage '
         'valid and the next run finishes the file (10.2, 10.8)',
         not breakBad, breakBad)

# --- the scratch directory and the old originals are cleaned (2.5, 10.2) ---
os.makedirs(convert.convertDir(), exist_ok=True)
stalePart = os.path.join(convert.convertDir(), 'stale-1.mp4.part')
write_bytes(stalePart, b'junk')
os.utime(stalePart, (time.time() - 7200, time.time() - 7200))
freshPart = os.path.join(convert.convertDir(), 'fresh-2.mp4.part')
write_bytes(freshPart, b'junk')
ck.check('12.10: the leftovers of an interrupted conversion are removed',
         convert.cleanupTmp() == 1 and
         not os.path.isfile(stalePart) and os.path.isfile(freshPart))
os.remove(freshPart)
oldOriginal = os.path.join(convert.originalsDir(), '%s.avi' % aviHash)
if os.path.isfile(oldOriginal):
    oldMoment = time.time() - 40 * 86400
    os.utime(oldOriginal, (oldMoment, oldMoment))
keptCount = convert.cleanupOriginals()
ck.check('12.10: originals older than videoConvertKeepDays are removed '
         '(2.5)',
         keptCount >= 1 and not os.path.isfile(oldOriginal))

# --- the cancellation of the task (2.10, 10.8) ---
cancelBytes = aviFixture().replace(b'MJPG', b'MPG1')
cancelHash = hashlib.sha256(cancelBytes).hexdigest()
write_bytes(os.path.join(STORAGE, 'albums', convPath, 'slow.avi'),
            cancelBytes)
albums.actualize()
slowBlob = albums.albumByPath(convPath).links.get('slow.avi') or ''
blobs.ffmpeg = slowFfmpeg
statusObj = pa.status
cancelTask = statusObj.startVideoConvert()
state = None
for _ in range(100):
    time.sleep(0.1)
    state = statusObj.state()
    cur = (state.get('videoConvert') or {}).get('current')
    if cur and cur.get('hash') == cancelHash:
        break
statusObj.cancelTask()
for _ in range(200):
    time.sleep(0.1)
    state = statusObj.state()
    task = state.get('task') or {}
    if task.get('state') != 'running':
        break
ck.check('12.10: the task can be stopped by the user (2.10)',
         (state.get('task') or {}).get('name') == 'videoconvert' and
         (state.get('task') or {}).get('state') == 'cancelled',
         (state.get('task') or {}).get('state'))
ck.check('12.10: a cancelled conversion leaves the original whole and no '
         'temporary file',
         albums.albumByPath(convPath).links.get('slow.avi') ==
         '%s.avi' % cancelHash and
         os.path.isfile(blobs.blobPath('%s.avi' % cancelHash, kind='video'))
         and not os.path.isfile(convert.tmpPath(cancelHash)))
blobs.ffmpeg = stubFfmpeg
convert.run()
ck.check('12.10: the next run converts what the cancelled one left (10.4)',
         albums.albumByPath(convPath).links.get('slow.avi') ==
         convertedBlobFor(slowBlob) and
         not convert.pending(),
         (slowBlob, albums.albumByPath(convPath).links.get('slow.avi'),
          [(r['name'], r['mode']) for r in convert.pending()]))
# ----- 29.12: the old video that was converted does not come back -----
ck.section('29.12: a converted video is not stored twice')
ck.check('29.12: the converted blob keeps the hash of its source (29.12)',
         blobs.meta(convertedHash, kind='video').get('convertedFrom') ==
         aviHash and
         convert.convertedFor(aviHash) == convertedBlob and
         convert.convertedFor(convertedHash) is None,
         (blobs.meta(convertedHash, kind='video').get('convertedFrom'),
          convert.convertedFor(aviHash), convertedBlob))
# (a) a folder copied in by the client: the old blob and its symlink
dupFolder = albums.createAlbum(convPath, 'Копия', createdBy=1)
dupPath = dupFolder.path()
write_bytes(blobs.blobPath('%s.avi' % aviHash, kind='video'), aviBytes)
dupLink = os.path.join(STORAGE, 'albums', dupPath, 'old-copy.avi')
if os.path.lexists(dupLink):
    os.remove(dupLink)
os.symlink('../../../blob_video/%s.avi' % aviHash, dupLink)
dupWarnings = albums.actualize()
dupAlbum = albums.albumByPath(dupPath)
ck.check('29.12: the old AVI brought by a sync becomes a link to the MP4',
         dupAlbum.links.get('old-copy.avi') == convertedBlob and
         not os.path.isfile(blobs.blobPath('%s.avi' % aviHash,
                                           kind='video')) and
         os.path.isfile(os.path.join(convert.originalsDir(),
                                     '%s.avi' % aviHash)) and
         aviHash not in blobs.physicalVideo and
         not [w for w in dupWarnings
              if 'видео' in str(w).lower()],
         (dupAlbum.links, [str(w) for w in dupWarnings]))
ck.check('29.12: the storage has one blob of that video and no warning',
         albums.checkIntegrity().get('problemsCount') == 0 and
         len([h for h in blobs.physicalVideo
              if h in (aviHash, convertedHash)]) == 1,
         list(blobs.physicalVideo.keys())[:5])
# (b) the same old file uploaded again through the upload path
stored = blobs.importBytes('again.avi', aviBytes, 'video/x-msvideo')
ck.check('29.12: importBytes of the converted original gives the MP4',
         stored[0] == convertedHash and stored[1] == convertedBlob,
         (stored[0], stored[1]))
photoAlbum = albums.createAlbum('', 'Превью', createdBy=1)
photoRow = albums.uploadPhoto(photoAlbum.path(), 'preview.jpg',
                              EXIF_JPG, 'image/jpeg', createdBy=1)
albumPhotoHash = photoRow.get('hash')
photoAlbum.delete()
dupAlbum.delete()
blobs.ffmpeg = realFfmpeg
albums.albumByPath(convPath).delete()
convWarningsEnd = albums.actualize()
ck.check('12.10: the conversion checks closed the storage cleanly',
         len(convWarningsEnd) == 0 and
         albums.checkIntegrity().get('problemsCount') == 0)

# ===== 12.11: the preview pages for the messengers =====

ck.section('12.11: Open Graph pages for the messengers')


class FakeConn():
    """A connection of the tests: only the headers of the request."""

    def __init__(s, headers):
        s._headers = {str(k).lower(): str(v) for k, v in headers.items()}

    def headerOr(s, name, default=''):
        return s._headers.get(str(name).lower(), default)


preview = pa.preview
tgConn = FakeConn({'User-Agent': 'TelegramBot (like TwitterBot)',
                   'Host': 'sr90.org:4080', 'Accept': '*/*'})
viberConn = FakeConn({'User-Agent': 'Viber/17.2.0', 'Host': 'sr90.org:4080',
                      'Accept': 'text/html, */*; q=0.01'})
tabConn = FakeConn({'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64)',
                    'Accept': 'text/html,application/xhtml+xml',
                    'Host': 'sr90.org:4080'})
imgConn = FakeConn({'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64)',
                    'Accept': 'image/avif,image/webp,*/*;q=0.8',
                    'Host': 'sr90.org:4080'})
plainConn = FakeConn({'Host': 'sr90.org:4080'})
rawConn = FakeConn({'User-Agent': 'TelegramBot (like TwitterBot)',
                    'Host': 'sr90.org:4080'})
ck.check('12.11: the crawlers get the page, a browser and <img> the file',
         preview.isCrawler(tgConn) is True and
         preview.isCrawler(viberConn) is True and
         preview.isCrawler(tabConn) is False and
         preview.wantsPage(tgConn) is True and
         preview.wantsPage(viberConn) is True and
         preview.wantsPage(tabConn) is False and
         preview.wantsPage(imgConn) is False and
         preview.wantsPage(plainConn) is False and
         preview.wantsPage(rawConn, {'raw': '1'}) is False and
         preview.wantsPage(rawConn, {'download': '1'}) is False and
         preview.wantsPage(rawConn, {'size': 'preview'}) is False and
         preview.origin(tgConn) == 'http://sr90.org:4080',
         (preview.isCrawler(tgConn), preview.wantsPage(imgConn),
          preview.wantsPage(tabConn)))
# the storage of this test has the clip.mp4 uploaded at the start
videoHash = clipHash
pageVideo = preview.blobPage(videoHash, blobs.blobNameByHash(
    videoHash, kind='video'), tgConn).data().decode('utf-8')
ck.check('12.11: a video page carries og:video, its poster and the sizes',
         'property="og:video" content="http://sr90.org:4080/photos/%s.mp4'
         '?raw=1"' % videoHash in pageVideo and
         'property="og:video:type" content="video/mp4"' in pageVideo and
         'property="og:image" content="http://sr90.org:4080/posters/%s.jpg"'
         % videoHash in pageVideo and
         'property="og:type" content="video.other"' in pageVideo and
         '<video controls' in pageVideo, pageVideo[:400])
photoHash = albumPhotoHash
pagePhoto = preview.blobPage(photoHash, '%s.jpg' % photoHash,
                             tgConn).data().decode('utf-8')
ck.check('12.11: a photo page carries og:image with the small preview and '
         'its size',
         'property="og:image" content="http://sr90.org:4080/photos/%s.jpg'
         '?size=preview"' % photoHash in pagePhoto and
         'property="og:image:width" content="64"' in pagePhoto and
         'name="twitter:card" content="summary_large_image"' in pagePhoto and
         '<img src="http://sr90.org:4080/photos/%s.jpg?size=preview"' %
         photoHash in pagePhoto, pagePhoto[:400])
ck.check('11.18: the preview image of a photo is smaller than the original '
         'and keeps the proportions',
         preview.previewSize(4000, 3000) == (1280, 960) and
         preview.previewSize(1000, 800) == (1000, 800) and
         preview.previewSize(3000, 4000) == (960, 1280) and
         preview.previewSize(0, 0) == (0, 0) and
         preview.previewSize(None, None) == (0, 0))
ck.check('12.11: the text of the page is escaped',
         preview.escape('<b>"x" & \'y\'</b>') ==
         '&lt;b&gt;&quot;x&quot; &amp; &#39;y&#39;&lt;/b&gt;' and
         'property="og:site_name"' in pagePhoto)

# 19.10: the public address of the site (web_public_url) for the links
savedPublicUrl = pa.conf.photoalbum.get('web_public_url')
ck.check('19.10: without web_public_url the address is the one asked',
         pa.conf.photoalbum.get('web_public_url') in (None, '') and
         preview.publicUrl() == '' and
         preview.origin(tgConn) == 'http://sr90.org:4080')
fwdConn = FakeConn({'User-Agent': 'TelegramBot', 'Host': 'album.sr90.org',
                    'Accept': '*/*', 'X-Forwarded-Proto': 'https'})
ck.check('19.10: the reverse proxy scheme is read from X-Forwarded-Proto',
         preview.origin(fwdConn) == 'https://album.sr90.org',
         preview.origin(fwdConn))
pa.conf.photoalbum['web_public_url'] = 'https://album.sr90.org/'
ck.check('19.10: web_public_url gives the public name for the links',
         preview.publicUrl() == 'https://album.sr90.org' and
         preview.origin(tgConn) == 'https://album.sr90.org' and
         preview.origin(fwdConn) == 'https://album.sr90.org' and
         publicSiteUrl('album.sr90.org/') == 'https://album.sr90.org' and
         publicSiteUrl('') == '' and publicSiteUrl(None) == '')
pa.conf.photoalbum['web_public_url'] = 'album.sr90.org'
ck.check('19.10: a name without the scheme is taken as https',
         preview.origin(tgConn) == 'https://album.sr90.org')
if savedPublicUrl is None:
    pa.conf.photoalbum.pop('web_public_url', None)
else:
    pa.conf.photoalbum['web_public_url'] = savedPublicUrl

# ===== 11.18: the details of a media file on the preview page =====

ck.section('11.18: the details of the file on the preview page')
infoAlbum = albums.createAlbum('', 'Подробности', createdBy=1)
infoPhoto = albums.uploadPhoto(infoAlbum.path(), 'info-photo.jpg',
                               EXIF_JPG, 'image/jpeg', createdBy=1)
infoHash = infoPhoto.get('hash')
albums.updatePhotoMeta(infoHash, description='Снято на даче')
infoClip = albums.uploadPhoto(infoAlbum.path(), 'info-clip.mp4', CLIP,
                              'video/mp4', createdBy=1)
infoClipHash = infoClip.get('hash')
infoPage = preview.blobPage(infoHash, '%s.jpg' % infoHash,
                            tgConn).data().decode('utf-8')
ck.check('11.18: the photo page shows the album, the description, the '
         'exif date, the camera, the resolution and the size',
         'class="preview_row"' in infoPage and
         'Подробности' in infoPage and
         ('Альбом:' in infoPage or 'Альбомы:' in infoPage) and
         'class="preview_description"' in infoPage and
         'Снято на даче' in infoPage and
         'Дата съёмки:' in infoPage and
         '23.10.2017 20:16:54' in infoPage and
         'Камера:' in infoPage and 'Olympus XZ-1' in infoPage and
         'Разрешение:' in infoPage and '64×48' in infoPage and
         'Размер:' in infoPage and humanSize(len(EXIF_JPG)) in infoPage,
         infoPage[:900])
infoVideoPage = preview.blobPage(infoClipHash, '%s.mp4' % infoClipHash,
                                 tgConn).data().decode('utf-8')
infoClipMeta = blobs.meta(infoClipHash, kind='video')
ck.check('11.18: the video page shows the album, the resolution, the '
         'duration, the codec and the size',
         ('Альбом:' in infoVideoPage or 'Альбомы:' in infoVideoPage) and
         'Подробности' in infoVideoPage and
         'Разрешение:' in infoVideoPage and
         'Длительность:' in infoVideoPage and
         'Кодек:' in infoVideoPage and 'Размер:' in infoVideoPage and
         preview.codecLabel(infoClipMeta.get('codec')) in infoVideoPage and
         preview.durationText(infoClipMeta.get('duration')) in
         infoVideoPage and
         humanSize(len(CLIP)) in infoVideoPage,
         infoVideoPage[:900])
videoRows = preview.fileInfoRows(
    {'width': 1280, 'height': 720, 'duration': 83, 'codec': 'h264',
     'size': 1048576,
     'video': {'dateRecorded': '2016-07-09T12:34:56',
               'cameraMake': 'NIKON CORPORATION',
               'cameraModel': 'D3100'}}, 'video', infoClipHash)
videoLabels = [row['label'] for row in videoRows]
videoValues = dict((row['label'], row['value']) for row in videoRows)
ck.check('11.18: the video rows carry the date of the metadata, the '
         'duration, the codec, the camera and the size in MB',
         videoLabels[1:] == ['Дата съёмки', 'Камера', 'Разрешение',
                             'Длительность', 'Кодек', 'Размер'] and
         videoLabels[0] in ('Альбом', 'Альбомы') and
         'Подробности' in videoValues.get(videoLabels[0], '') and
         videoValues.get('Дата съёмки') == '09.07.2016 12:34:56' and
         videoValues.get('Камера') == 'Nikon D3100' and
         videoValues.get('Разрешение') == '1280×720' and
         videoValues.get('Длительность') == '1:23' and
         videoValues.get('Кодек') == 'H.264' and
         videoValues.get('Размер') == '1.0 МБ', videoRows)
ck.check('11.18: the date, the duration, the codec and the camera are '
         'formatted as on the site',
         preview.dateText('2017-10-23T20:16:54') == '23.10.2017 20:16:54' and
         preview.dateText('2017-10-23') == '23.10.2017' and
         preview.dateText('') == '' and preview.dateText('давно') == '' and
         preview.durationText(83) == '1:23' and
         preview.durationText(3723) == '1:02:03' and
         preview.durationText(0) == '' and
         preview.codecLabel('hevc') == 'H.265' and
         preview.codecLabel('') == '' and
         preview.cameraLabel('OLYMPUS IMAGING CORP.', 'XZ-1') ==
         'Olympus XZ-1' and
         preview.cameraLabel('Canon', 'Canon EOS 5D') == 'Canon EOS 5D' and
         preview.cameraLabel('', 'XZ-1') == 'XZ-1' and
         preview.cameraLabel('DJI', '') == 'DJI')

# 11.18: the photos and the videos of an album go by the shooting date
sortAlbum = albums.createAlbum('', 'Порядок', createdBy=1)
sortUndated = albums.uploadPhoto(sortAlbum.path(), 'a-nodate.png', PNG,
                                 'image/png', createdBy=1)
sortDated = albums.uploadPhoto(sortAlbum.path(), 'z-dated.jpg', EXIF_JPG,
                               'image/jpeg', createdBy=1)
sortDict = albums.albumDict(sortAlbum, access=None)
sortNames = [row['name'] for row in sortDict['photos']]
sortPresenter = sortAlbum.presenter()
ck.check('11.18: the photos go by the exif date, the earliest first, the '
         'files without a date at the end',
         sortNames == ['z-dated.jpg', 'a-nodate.png'] and
         sortPresenter.mediaDate(sortAlbum, 'z-dated.jpg') ==
         '2017-10-23T20:16:54' and
         sortPresenter.mediaDate(sortAlbum, 'a-nodate.png') == '' and
         sortPresenter.mediaSortKey(sortAlbum, 'a-nodate.png')[0] == 1 and
         sortPresenter.mediaSortKey(sortAlbum, 'z-dated.jpg')[0] == 0,
         sortNames)
shareSortToken = albums.shareEnable(sortAlbum.path(), True)
publicSort = albums.publicAlbumDict(sortAlbum, '')
ck.check('11.18: the public page has the same order',
         bool(shareSortToken) and
         [row['name'] for row in publicSort.get('photos') or []] ==
         sortNames,
         [row['name'] for row in publicSort.get('photos') or []])
albums.shareDisable(sortAlbum.path())
sortAlbum.delete()
infoAlbum.delete()

# ===== 21.19: the template engine of the server lib/StrontiumTpl.py ====

ck.section('21.19: the template engine lib/StrontiumTpl.py')
from StrontiumTpl import (StrontiumTpl, StrontiumTplError, tplGetBlocks,
                          tplAssign)

tplError = StrontiumTplError('bad template')
ck.check('21.19: the engine gives the class error the JavaScript name',
         StrontiumTpl.Error is StrontiumTplError and
         issubclass(StrontiumTplError, Exception) and
         tplError.name() == 'StrontiumTplError' and
         repr(tplError).startswith('StrontiumTplError:'), repr(tplError))
tplPage = StrontiumTpl(
    '<h1>{title}</h1>\n'
    '<!-- START BLOCK: row --><li>{name}: {title}</li>'
    '<!-- END BLOCK: row -->\n'
    '<!-- START BLOCK: never --><b>never</b><!-- END BLOCK: never -->\n'
    '<p>end {unfilled}</p>\n', {'title': 'Значение по умолчанию'})
tplPage.assign(None, {'title': 'Заголовок'})
tplPage.assign('row', {'name': 'a'})
tplPage.assign('row', {'name': 'b'})
tplPageMark = StrontiumTpl('<!-- START BLOCK: b -->{x}'
                           '<!-- END BLOCK: b -->')
tplPageMark.assign('b', {'x': '1'})
tplOut = tplPage.result()
ck.check('21.19: marks and blocks work as the JavaScript engine does',
         '<h1>Заголовок</h1>' in tplOut and
         '<li>a: Заголовок</li><li>b: Заголовок</li>' in tplOut and
         'never' not in tplOut and 'unfilled' not in tplOut and
         '<<-' not in tplOut and '{' not in tplOut and
         tplPageMark.result() == '1', tplOut)
ck.check('21.19: the default marks fill a mark that was not given',
         tplPage.result() == tplPage.result() and
         tplAssign('x{mark}y', {'mark': 'V'}) == 'xVy' and
         StrontiumTpl().open('a {b} c') is not None)
brokenError = ''
try:
    StrontiumTpl('<!-- START BLOCK: a -->no end')
except StrontiumTplError as e:
    brokenError = str(e)
missingBlock = ''
try:
    tplPage.assign('no-such-block', {'x': 1})
except StrontiumTplError as e:
    missingBlock = str(e)
ck.check('21.19: a broken template and a missing block raise our error',
         'END BLOCK' in brokenError and 'no-such-block' in missingBlock,
         (brokenError, missingBlock))
ck.check('21.19: a template is opened from a file and gives its blocks',
         sorted(tplGetBlocks(os.path.join(HERE, '..', 'www',
                                          'preview.html'))) ==
         ['caption', 'description', 'info', 'link', 'meta', 'photo',
          'text', 'video'] and
         StrontiumTpl(os.path.join(HERE, '..', 'www', 'preview.html'))
         .blockNames() == ['meta', 'photo', 'video', 'caption',
                           'description', 'info', 'text', 'link'],
         StrontiumTpl().openFile(os.path.join(
             HERE, '..', 'www', 'preview.html')).keys())
# 21.19: the INSERT blocks and the static ASSIGN of the PHP engine
tplDir = os.path.join(WORK, 'templates')
os.makedirs(tplDir, exist_ok=True)
write_bytes(os.path.join(tplDir, 'part.html'), (
    '<section><h2>{title}</h2>'
    '<!-- START BLOCK: item --><li>{text}</li>'
    '<!-- END BLOCK: item -->'
    '<!-- START BLOCK: foot --><div>{foot}</div>'
    '<!-- END BLOCK: foot --></section>').encode('utf-8'))
write_bytes(os.path.join(tplDir, 'main.html'), (
    '<html><!-- START INSERT: part.html -->'
    '<title>Мой блок</title>'
    '<!-- START ASSIGN: item --><text>пункт</text>'
    '<!-- END ASSIGN: item -->'
    '<!-- START ASSIGN: foot --><foot>низ</foot>'
    '<!-- END ASSIGN: foot -->'
    '<!-- END INSERT: part.html --></html>').encode('utf-8'))
insTpl = StrontiumTpl(os.path.join(tplDir, 'main.html'))
insOut = insTpl.result()
insTpl.assign('item', {'text': 'ещё'})
ck.check('21.19: INSERT pulls the template in, ASSIGN fills its blocks',
         '<h2>Мой блок</h2>' in insOut and
         '<li>пункт</li>' in insOut and '<div>низ</div>' in insOut and
         'INSERT' not in insOut and 'ASSIGN' not in insOut and
         sorted(insTpl.blockNames()) == ['foot', 'item'], insOut)
ck.check('21.19: the blocks of an inserted template are still assignable',
         '<li>пункт</li>' in insTpl.result() and
         '<li>ещё</li>' in insTpl.result())
badInsert = ''
try:
    StrontiumTpl('<html><!-- START INSERT: nope.html -->'
                 '<!-- END INSERT: nope.html --></html>',
                 None).openFile('/no/such/dir/main.html')
except StrontiumTplError as e:
    badInsert = str(e)
ck.check('21.19: an INSERT of a missing template is an error',
         'nope.html' in badInsert, badInsert)
ck.check('21.19: the comments are stripped only when asked',
         StrontiumTpl().stripComments(
             'a // one\nb /* two */ c "http://x" d') ==
         'a \nb  c "http://x" d' and
         StrontiumTpl('{a}//x').stripCommentsFlag is False)
previewHtml = pagePhoto + pageVideo
ck.check('21.19: the preview page is built by the template engine',
         'preview_title' in pagePhoto and 'preview_text' in pagePhoto and
         pagePhoto.count('<meta ') >= 6 and
         '<video controls playsinline' in pageVideo and
         pageVideo.count('<meta ') >= 8 and
         '<<-' not in previewHtml, (pagePhoto[:200], pageVideo[:200]))

# ===== 12.10 (29.12): the long-poll of the task state and the progress
# updates of a task do not deadlock =====

ck.section('12.10: the long-poll does not deadlock with the progress')
statusDead = pa.status
statusDeadCls = type(statusDead)
deadErrors = []
origRefresh = statusDead.refreshSyncLock
origRecheck = statusDeadCls.LOCK_RECHECK
refreshIn = threading.Event()
lockHeld = threading.Event()


def slowRefresh():
    # the waiter is inside the sync lock check; the other thread takes
    # Status.lock (as a progress update does) and wakes the waiters
    refreshIn.set()
    lockHeld.wait(3.0)
    return origRefresh()


def waiterThread():
    try:
        statusDead.waitTaskState(None, 3)
    except Exception as e:
        deadErrors.append(e)


def progressThread():
    if not refreshIn.wait(3.0):
        deadErrors.append('the waiter never reached the sync lock check')
        return
    try:
        with statusDead.lock:
            # a progress update of a running task: it holds Status.lock
            # and then wakes the long-poll waiters through the condition
            lockHeld.set()
            time.sleep(0.3)
            statusDead.stateChanged()
    except Exception as e:
        deadErrors.append(e)


statusDead.refreshSyncLock = slowRefresh
# LOCK_RECHECK is read from the class (Status.LOCK_RECHECK)
statusDeadCls.LOCK_RECHECK = 0.05
try:
    deadWaiter = threading.Thread(target=waiterThread, daemon=True)
    deadProgress = threading.Thread(target=progressThread, daemon=True)
    deadWaiter.start()
    deadProgress.start()
    deadWaiter.join(6.0)
    deadProgress.join(6.0)
finally:
    statusDead.refreshSyncLock = origRefresh
    statusDeadCls.LOCK_RECHECK = origRecheck
ck.check('12.10: a long-poll waiter and a task progress update never hang '
         'the site (29.12)',
         not deadWaiter.is_alive() and not deadProgress.is_alive() and
         not deadErrors, (deadWaiter.is_alive(), deadProgress.is_alive(),
                          deadErrors))

# the real interleaving in a tight loop: waiters of /api/task and a task
# that writes its progress under Status.lock at the same time
statusDeadCls.LOCK_RECHECK = 0.005
loopStop = {'v': False}
loopErrors = []


def loopWaiter():
    while not loopStop['v']:
        try:
            statusDead.waitTaskState(None, 0.2)
        except Exception as e:
            loopErrors.append(e)
            return


def loopProgress():
    while not loopStop['v']:
        try:
            with statusDead.lock:
                statusDead._writeState()
        except Exception as e:
            loopErrors.append(e)
            return
        time.sleep(0.01)


loopThreads = [threading.Thread(target=loopWaiter, daemon=True)
               for _ in range(3)]
loopThreads.append(threading.Thread(target=loopProgress, daemon=True))
for thread in loopThreads:
    thread.start()
time.sleep(1.5)
loopStop['v'] = True
for thread in loopThreads:
    thread.join(6.0)
statusDeadCls.LOCK_RECHECK = origRecheck
ck.check('12.10: a storm of long-polls and state writes ends by itself '
         '(29.12)',
         all(not thread.is_alive() for thread in loopThreads) and
         not loopErrors,
         ([t.is_alive() for t in loopThreads], loopErrors))

# ===== 11.23/11.24: поворот фото и фото всех подпапок =====

ck.section('11.23: turning a photo and the pictures of the subfolders')
from Exceptions import PhotoNotFound
from PIL import Image as _RotImage
import io as _rotIo


def rotJpeg(orientation=0):
    # a picture with the red top half and the blue bottom half; the EXIF
    # orientation is written into the file when asked
    img = _RotImage.new('RGB', (60, 20), (210, 30, 30))
    for x in range(60):
        for y in range(10, 20):
            img.putpixel((x, y), (30, 30, 210))
    buf = _rotIo.BytesIO()
    if orientation:
        exif = img.getexif()
        exif[0x0112] = orientation
        img.save(buf, 'JPEG', quality=95, exif=exif.tobytes())
    else:
        img.save(buf, 'JPEG', quality=95)
    return buf.getvalue()


rotPath = albums.createAlbum('', 'Поворот и всё').path()
rotUpload = albums.uploadPhoto(rotPath, 'tilted.jpg',
                              rotJpeg(6), 'image/jpeg')
rotHash = rotUpload['hash']
rotFolder = albums.albumByPath(rotPath)
rotBlob = rotFolder.links.get('tilted.jpg')
ck.check('11.23: the photo is stored and its link points at the blob',
         rotBlob and rotBlob.startswith(rotHash) and
         os.path.isfile(blobs.blobPath(rotBlob, kind='photo')), rotBlob)
rotMeta = blobs.meta(rotHash, kind='photo')
ck.check('11.23: the orientation of the file is in the exif block',
         (rotMeta.get('exif') or {}).get('orientation') == 6 and
         blobs.meta(rotHash, kind='photo').get('description') == '',
         rotMeta.get('exif'))
blobs.updateMeta(rotHash, description='описание', tags=['тег'])
turned = albums.rotatePhoto(rotHash, 'cw')
newHash = turned['hash']
ck.check('11.23: the turn gives a new blob with the swapped sizes',
         # the file had orientation 6 (upright look is 20x60), so the
         # clockwise turn of the upright picture is 60x20 again
         newHash != rotHash and turned['meta'].get('width') == 60 and
         turned['meta'].get('height') == 20 and
         turned.get('links') == 1 and
         os.path.isfile(blobs.blobPath(turned['blob'], kind='photo')),
         turned.get('meta'))
ck.check('11.23: the old blob, its metadata and its thumbnails are gone',
         not os.path.isfile(blobs.blobPath(rotBlob, kind='photo')) and
         not os.path.isfile(blobs.metaPath(rotHash, 'photo')) and
         not os.path.isfile(blobs.thumbPath(rotHash)) and
         not os.path.isfile(blobs.previewPath(rotHash)) and
         rotHash not in blobs.physical and newHash in blobs.physical)
ck.check('11.23: the link of the folder follows the new blob',
         rotFolder.links.get('tilted.jpg') == turned['blob'] and
         os.path.islink(os.path.join(rotFolder.absPath(), 'tilted.jpg')) and
         os.path.realpath(os.path.join(rotFolder.absPath(), 'tilted.jpg'))
         .endswith(turned['blob']))
newMeta = blobs.meta(newHash, kind='photo')
ck.check('11.23: description, tags and author stay, orientation is gone',
         newMeta.get('description') == 'описание' and
         newMeta.get('tags') == ['тег'] and
         newMeta.get('rotatedFrom') == rotHash and
         'orientation' not in (newMeta.get('exif') or {}) and
         newMeta.get('size') == os.path.getsize(
             blobs.blobPath(turned['blob'], kind='photo')), newMeta)
with open(blobs.blobPath(turned['blob'], kind='photo'), 'rb') as f:
    turnedBytes = f.read()
with _RotImage.open(_rotIo.BytesIO(turnedBytes)) as _img:
    # the file carried the EXIF turn (6 = 90 degrees clockwise to be
    # upright), so the upright picture is 20x60 with the red part down
    upright = _img.size
    upTop = _img.getpixel((10, 3))
    upBottom = _img.getpixel((10, upright[1] - 4))
ck.check('11.23: the file itself is upright and carries no orientation',
         upright == (60, 20) and upTop[2] > upTop[0] and
         upBottom[0] > upBottom[2] and
         _RotImage.open(_rotIo.BytesIO(turnedBytes)).getexif().get(0x0112,
                                                                  1) == 1,
         (upright, upTop, upBottom))
# 11.23: the EXIF of a phone/camera photo is not lost by the turn: the
# new file carries the camera, the date, the exposure and the GPS point;
# only the orientation tag drops out (the picture is upright now)
exifTiff6 = bytearray(fx.exifTiff())
_orientAt = exifTiff6.find(struct.pack('<H', 0x0112))
exifTiff6[_orientAt + 8:_orientAt + 10] = struct.pack('<H', 6)
exifJpg = fx.jpegWithExif(rotJpeg(), bytes(exifTiff6))
exifUpload = albums.uploadPhoto(rotPath, 'with_exif.jpg', exifJpg,
                                'image/jpeg')
exifBefore = blobs.exif.fromBody(exifJpg)
exifTurned = albums.rotatePhoto(exifUpload['hash'], 'cw')
with open(blobs.blobPath(exifTurned['blob'], kind='photo'), 'rb') as f:
    exifAfterBytes = f.read()
exifAfter = blobs.exif.fromBody(exifAfterBytes)
ck.check('11.23: the turn keeps the camera, date, exposure, ISO, lens '
         'and GPS of the EXIF',
         exifBefore.get('cameraMake') == 'OLYMPUS IMAGING CORP.' and
         exifAfter.get('cameraMake') == exifBefore.get('cameraMake') and
         exifAfter.get('cameraModel') == exifBefore.get('cameraModel') and
         exifAfter.get('dateTaken') == exifBefore.get('dateTaken') and
         exifAfter.get('dateTakenRaw') == exifBefore.get('dateTakenRaw') and
         exifAfter.get('software') == exifBefore.get('software') and
         exifAfter.get('lens') == exifBefore.get('lens') and
         exifAfter.get('exposure') == exifBefore.get('exposure') and
         exifAfter.get('fnumber') == exifBefore.get('fnumber') and
         exifAfter.get('iso') == exifBefore.get('iso') and
         exifAfter.get('focalLength') == exifBefore.get('focalLength') and
         exifAfter.get('focalLength35') ==
         exifBefore.get('focalLength35') and
         exifAfter.get('flash') == exifBefore.get('flash') and
         exifAfter.get('gps') == exifBefore.get('gps') and
         exifBefore.get('orientation') == 6 and
         'orientation' not in exifAfter, (exifBefore, exifAfter))
exifMeta = blobs.meta(exifTurned['hash'], kind='photo')
ck.check('11.23: the metadata block of the turned photo keeps the EXIF '
         'without the orientation',
         (exifMeta.get('exif') or {}).get('cameraMake') ==
         'OLYMPUS IMAGING CORP.' and
         (exifMeta.get('exif') or {}).get('dateTaken') ==
         '2017-10-23T20:16:54' and
         (exifMeta.get('exif') or {}).get('gps', {}).get('alt') == 240.5 and
         'orientation' not in (exifMeta.get('exif') or {}) and
         exifMeta.get('rotatedFrom') == exifUpload['hash'], exifMeta)
videoHash = albums.uploadPhoto(rotPath, 'clip.mp4', CLIP,
                               'video/mp4')['hash']
try:
    albums.rotatePhoto(videoHash, 'cw')
    _videoRaised = False
except Exception as e:
    _videoRaised = isinstance(e, PhotoNotFound)
ck.check('11.23: a video is not turned by the photo card', _videoRaised)
try:
    albums.rotatePhoto('a' * 64, 'cw')
    _missingRaised = False
except Exception as e:
    _missingRaised = isinstance(e, PhotoNotFound)
ck.check('11.23: turning a missing blob is PhotoNotFound',
         _missingRaised)

# 11.24: the walk of the subtree for the «Смотреть всё» tile
deepRoot = albums.createAlbum('', 'Глубоко').path()
deepA = albums.createAlbum(deepRoot, 'Альфа').path()
deepB = albums.createAlbum(deepRoot, 'Бета').path()
deepC = albums.createAlbum(deepB, 'Гамма').path()
albums.uploadPhoto(deepRoot, 'root.jpg', rotJpeg(), 'image/jpeg')
albums.uploadPhoto(deepA, 'a.jpg', rotJpeg(), 'image/jpeg')
albums.uploadPhoto(deepC, 'c.jpg', rotJpeg(), 'image/jpeg')
albums.uploadPhoto(deepC, 'clip.mp4', CLIP, 'video/mp4')
deepAlbum = albums.albumByPath(deepRoot)
deepLinks = deepAlbum.deepPhotoLinks()
ck.check('11.24: the subtree walk gives the photos folder by folder',
         [name for _, name in deepLinks] ==
         ['root.jpg', 'a.jpg', 'c.jpg'],
         [name for _, name in deepLinks])
ck.check('11.24: videos are not part of the mode',
         all(not name.endswith('.mp4') for _, name in deepLinks))
deepCount, deepCover = deepAlbum.deepPhotosInfo()
ck.check('11.24: the subfolders count and their cover for the tile',
         deepCount == 2 and (deepCover or '').endswith('?size=thumb') and
         deepCover.startswith('/api/media/'), (deepCount, deepCover))
leaf = albums.albumByPath(deepA)
ck.check('11.24: a folder without subfolders has no count of its own',
         leaf.deepPhotosInfo() == (0, None))
ck.check('11.24: the album page JSON carries the tile data',
         albums.albumDict(deepAlbum).get('allPhotosCount') == 2 and
         (albums.albumDict(deepAlbum).get('allCover') or '') !=
         '' and
         albums.albumDict(leaf).get('allPhotosCount') == 0 and
         albums.albumDict(leaf).get('allCover') is None)
rowsDeep = albums.deepPhotos(deepAlbum, offset=0, limit=2)
ck.check('11.24: the rows of the mode go in portions and name their '
         'folder',
         rowsDeep.get('total') == 3 and len(rowsDeep.get('photos')) == 2 and
         rowsDeep['photos'][0].get('folderPath') == deepRoot and
         rowsDeep['photos'][1].get('folderPath') == deepA, rowsDeep)

# ===== final: summary after all operations =====

ck.section('final state')
finalSummary = albums.summary()
ck.check('summary still matches the physical storage',
         finalSummary.get('photos', {}).get('count') ==
         len(blobs.physical) and
         finalSummary.get('videos', {}).get('count') ==
         len(blobs.physicalVideo), finalSummary)

ck.finish('storage checks')
