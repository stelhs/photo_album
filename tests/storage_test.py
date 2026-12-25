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
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from testlib import (start_photoalbum, Checker, read_bytes, read_json,
                     write_bytes, write_json, dir_names, pick_port)

WORK = os.environ.get('PA_TEST_WORK') or os.path.join(
    tempfile.gettempdir(), 'photoalbum_storage_test')
PORT = pick_port(18097, 'PA_TEST_PORT')

pa, _ = start_photoalbum(WORK, port=PORT, startUi=False)
ck = Checker()
STORAGE = os.path.join(WORK, 'storage')
import exif_fixture as fx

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
folder = albums.createFolder('', 'Тестовая папка', description='Описание',
                             tags=['t1', 't1', 't2'], createdBy=7)
ck.check('createFolder makes a slug, stores metadata and createdBy',
         folder.path() == 'testovaya-papka' and
         folder.name() == 'Тестовая папка' and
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
dup = albums.createFolder('', 'Тестовая папка', createdBy=1)
ck.check('duplicate folder title gets a unique slug',
         dup.path() == 'testovaya-papka-2' and dup.name() ==
         'Тестовая папка', dup.path())
try:
    albums.createFolder('', '   ')
    emptyErr = False
except Exception as e:
    emptyErr = type(e).__name__ == 'AlbumError'
ck.check('empty folder name is rejected', emptyErr)
sub = albums.createFolder(folder.path(), 'Дочерняя', createdBy=1)
ck.check('child folder and displayPath',
         sub.path() == 'testovaya-papka/dochernyaya' and
         albums.displayPath(sub.path()) == 'Тестовая папка / Дочерняя' and
         [f.path() for f in albums.childFolders(folder.path())] ==
         [sub.path()] and
         [f.path() for f in albums.rootFolders()] ==
         sorted([folder.path(), dup.path()]), sub.path())
ck.check('childFolders follows a folder move (children index)',
         [f.path() for f in albums.childFolders(folder.path())] ==
         [sub.path()] and
         [f.path() for f in albums.childFolders('')] ==
         sorted([folder.path(), dup.path()]))
moved = albums.updateFolder(sub.path(), name='Новое имя',
                            description='Новое описание', tags='x y',
                            parentPath=dup.path())
ck.check('updateFolder renames and moves the directory',
         moved.path() == 'testovaya-papka-2/novoe-imya' and
         moved.name() == 'Новое имя' and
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
    albums.updateFolder(moved.path(), parentPath=moved.path())
    selfMove = False
except Exception as e:
    selfMove = type(e).__name__ == 'AlbumError'
ck.check('a folder cannot be moved into its own subtree', selfMove)
ck.check('childFolders follows a move to another parent',
         albums.childFolders(folder.path()) == [] and
         [f.path() for f in albums.childFolders(dup.path())] ==
         [moved.path()] and
         albums.folderByName(dup.path(), 'Новое имя') is moved,
         ([f.path() for f in albums.childFolders(dup.path())],
          [f.path() for f in albums.childFolders(folder.path())]))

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
         'ruchnaya-papka' in albums.folders and
         'manual' not in albums.folders and
         os.path.isdir(os.path.join(STORAGE, 'albums', 'ruchnaya-papka')),
         list(albums.folders.keys()))
ck.check('actualize imports files into content-addressed blobs',
         os.path.isfile(os.path.join(STORAGE, 'blob_photo',
                                     '%s.jpg' % manualHash)) and
         os.path.isfile(os.path.join(STORAGE, 'blob_photo',
                                     '%s.png' % pngHash)) and
         os.path.isfile(os.path.join(STORAGE, 'blob_video',
                                     '%s.mp4' % clipHash)),
         (manualHash, pngHash, clipHash))
ck.check('actualize creates valid relative symlinks',
         all(os.path.islink(os.path.join(STORAGE, 'albums',
                                         'ruchnaya-papka', name)) and
             os.path.exists(os.path.join(STORAGE, 'albums',
                                         'ruchnaya-papka', name))
             for name in ('photo1.jpg', 'photo1_copy.jpg',
                          'photo2.png')) and
         os.path.islink(os.path.join(STORAGE, 'albums', 'ruchnaya-papka',
                                     'nested', 'clip.mp4')) and
         not os.path.islink(os.path.join(STORAGE, 'albums',
                                         'ruchnaya-papka', 'ignore.txt')),
         dir_names(os.path.join(STORAGE, 'albums', 'ruchnaya-papka')))
ck.check('duplicate content uses one blob and two links',
         albums.folders['ruchnaya-papka'].links.get('photo1.jpg') ==
         '%s.jpg' % manualHash and
         albums.folders['ruchnaya-papka'].links.get('photo1_copy.jpg') ==
         '%s.jpg' % manualHash and
         len(albums.folders['ruchnaya-papka'].links) == 3 and
         list(blobs.physical.values()).count('%s.jpg' % manualHash) == 1)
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
ck.check('manual metadata is kept after actualize',
         albums.folders['ruchnaya-papka'].name() == 'Ручная папка' and
         albums.folders['ruchnaya-papka'].description() == 'из диска' and
         albums.folders['ruchnaya-papka'].tags() == ['ручная', 'тест'] and
         albums.folders['ruchnaya-papka'].createdBy() == 7)
nestedFolder = albums.folderByPath('ruchnaya-papka/nested')
ck.check('subfolder without metadata gets minimal metadata.json',
         os.path.isfile(os.path.join(STORAGE, 'albums',
                                     'ruchnaya-papka', 'nested',
                                     'metadata.json')) and
         nestedFolder.name() == 'nested' and
         nestedFolder.privacy() == 'public' and
         nestedFolder.description() == '')
ck.check('tree.json and linkmap.json are written',
         os.path.isfile(albums.treeFilePath()) and
         os.path.isfile(albums.linkMapPath()) and
         'ruchnaya-papka' in (albums.tree.foldersData() or {}) and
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
# remove the non-media file and run actualize again: idempotent
os.remove(os.path.join(STORAGE, 'albums', 'ruchnaya-papka', 'ignore.txt'))
countsBefore = (len(blobs.physical), len(blobs.physicalVideo),
                len(albums.folders['ruchnaya-papka'].links))
warnings2 = albums.actualize()
countsAfter = (len(blobs.physical), len(blobs.physicalVideo),
               len(albums.folders['ruchnaya-papka'].links))
ck.check('actualize is idempotent on a clean storage',
         warnings2 == [] and countsBefore == countsAfter,
         (warnings2, countsBefore, countsAfter))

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
slugA = albums.folderByName('', 'Отчёт 2024! (черновик)')
slugB = albums.folderByName('', 'Отчёт 2024 (черновик)')
ck.check('actualize renames manual folders to latin slugs',
         slugA is not None and slugB is not None and
         slugA.path() == 'otchet-2024-chernovik-2' and
         slugB.path() == 'otchet-2024-chernovik' and
         not os.path.exists(rawA) and not os.path.exists(rawB) and
         'otchet-2024-chernovik' in diskNames and
         'otchet-2024-chernovik-2' in diskNames,
         (diskNames, getattr(slugA, '_path', None),
          getattr(slugB, '_path', None)))
childA = albums.folderByName(slugA.path(), 'Вложенная папка 2')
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
             for path in albums.folders), sorted(albums.folders))
ck.check('a manual folder keeps the Russian display name',
         slugA.name() == 'Отчёт 2024! (черновик)' and
         slugB.name() == 'Отчёт 2024 (черновик)' and
         childA.name() == 'Вложенная папка 2' and
         albums.displayPath(slugA.path()) == 'Отчёт 2024! (черновик)' and
         albums.displayPath(childA.path()) ==
         'Отчёт 2024! (черновик) / Вложенная папка 2',
         [slugA.name(), childA.name()])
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
         albums.folderByName('', 'Отчёт 2024! (черновик)').path() ==
         'otchet-2024-chernovik-2' and
         albums.migration.get('renames', 0) >= 8,
         (warningsSlug, albums.migration))
# a folder renamed by hand gets a slug of its new name too
slugMoved = albums.updateFolder(slugB.path(), name='Отчёт 2024 (новый)')
ck.check('a folder renamed by hand gets a slug of the new name',
         slugMoved.path() == 'otchet-2024-novyy' and
         slugMoved.name() == 'Отчёт 2024 (новый)' and
         os.path.isdir(os.path.join(albumsDir, 'otchet-2024-novyy')),
         slugMoved.path())
albums.deleteFolder(albums.folderByName('', 'Отчёт 2024 (новый)').path())
albums.deleteFolder(albums.folderByName('', 'Отчёт 2024! (черновик)').path())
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
         albums.tree.load() is None and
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
albums.tree.rebuild()
ck.check('tree.json is rebuilt after corruption',
         os.path.isfile(treeFile) and
         'ruchnaya-papka' in (albums.tree.foldersData() or {}))
write_bytes(treeFile, treeBackup)

# ===== copy/move/delete links, folders, blobs =====

ck.section('copy, move, delete and cleanup')
copyTarget = albums.createFolder('', 'Копии', createdBy=1)
resCopy = albums.copyPhotos('ruchnaya-papka', copyTarget.path(),
                            ['photo2.png'])
ck.check('copyPhotos creates a link to the same blob',
         resCopy.get('copied') == 1 and
         resCopy.get('links') == ['photo2.png'] and
         albums.folders[copyTarget.path()].links.get('photo2.png') ==
         '%s.png' % pngHash and
         'photo2.png' in albums.folders['ruchnaya-papka'].links, resCopy)
resSkip = albums.copyPhotos('ruchnaya-papka', copyTarget.path(),
                            ['photo2.png'])
ck.check('copyPhotos is idempotent for a blob already in the target',
         resSkip.get('copied') == 0 and
         resSkip.get('skipped') == ['photo2.png'], resSkip)
resMove = albums.movePhotos('ruchnaya-papka', copyTarget.path(),
                            ['photo1_copy.jpg'])
ck.check('movePhotos moves only selected links',
         resMove.get('moved') == 1 and
         resMove.get('links') == ['photo1_copy.jpg'] and
         'photo1_copy.jpg' not in
         albums.folders['ruchnaya-papka'].links and
         'photo1_copy.jpg' in albums.folders[copyTarget.path()].links,
         resMove)
resMoveSkip = albums.movePhotos('ruchnaya-papka', copyTarget.path(),
                                ['photo2.png'])
ck.check('movePhotos into a folder with the same blob removes source link',
         resMoveSkip.get('moved') == 0 and
         resMoveSkip.get('skipped') == ['photo2.png'] and
         'photo2.png' not in albums.folders['ruchnaya-papka'].links,
         resMoveSkip)
try:
    albums.copyPhotos('ruchnaya-papka', copyTarget.path(), ['missing.png'])
    missingCopy = False
except Exception as e:
    missingCopy = type(e).__name__ == 'PhotoNotFound'
ck.check('copyPhotos of an unknown link raises PhotoNotFound', missingCopy)

# deleteLink: the blob stays until actualization
tmpFolder = albums.createFolder('', 'Удаление', createdBy=1)
uploaded = albums.uploadPhoto(tmpFolder.path(), 'del.png', PNG,
                              'image/png', createdBy=1)
delHash = uploaded.get('hash')
ck.check('uploadPhoto stores a link and returns the row',
         uploaded.get('hash') == pngHash and
         uploaded.get('name') == 'del.png' and
         albums.folders[tmpFolder.path()].links.get('del.png') ==
         '%s.png' % pngHash, uploaded)
albums.deleteLink(tmpFolder.path(), 'del.png')
ck.check('deleteLink removes only the link',
         not albums.folders[tmpFolder.path()].links and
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
write_bytes(os.path.join(STORAGE, '.cache', 'thumbs',
                         '%s.jpg' % orphanHash), b'\xff\xd8\xff')
write_bytes(os.path.join(STORAGE, '.cache', 'posters',
                         '%s.jpg' % orphanHash), b'\xff\xd8\xff')
albums.actualize()
ck.check('actualize removes an orphan blob, metadata, thumb and poster',
         not os.path.exists(os.path.join(STORAGE, 'blob_photo',
                                         '%s.png' % orphanHash)) and
         not os.path.exists(os.path.join(STORAGE, 'blob_photo',
                                         '%s.json' % orphanHash)) and
         not os.path.exists(os.path.join(STORAGE, '.cache', 'thumbs',
                                         '%s.jpg' % orphanHash)) and
         not os.path.exists(os.path.join(STORAGE, '.cache', 'posters',
                                         '%s.jpg' % orphanHash)))

# deleteFolder removes the subtree from the map and the disk
delRoot = albums.createFolder('', 'Удалить корень', createdBy=1)
delChild = albums.createFolder(delRoot.path(), 'Ребёнок', createdBy=1)
albums.uploadPhoto(delChild.path(), 'x.png', PNG, 'image/png',
                   createdBy=1)
albums.deleteFolder(delRoot.path())
ck.check('deleteFolder removes the folder, its subfolders and disk tree',
         delRoot.path() not in albums.folders and
         delChild.path() not in albums.folders and
         not os.path.exists(os.path.join(STORAGE, 'albums',
                                         delRoot.path())))
# deleteMediaHash removes all links and the blob
mediaFolderA = albums.createFolder('', 'Медиа A', createdBy=1)
mediaFolderB = albums.createFolder('', 'Медиа B', createdBy=1)
rowA = albums.uploadPhoto(mediaFolderA.path(), 'm.png', PNG,
                          'image/png', createdBy=1)
albums.copyPhotos(mediaFolderA.path(), mediaFolderB.path(), ['m.png'])
deleted = albums.deleteMediaHash(rowA.get('hash'))
ck.check('deleteMediaHash removes every link and the blob',
         deleted.get('hash') == pngHash and deleted.get('links') == 3 and
         'm.png' not in albums.folders[mediaFolderA.path()].links and
         'm.png' not in albums.folders[mediaFolderB.path()].links and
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
ck.check('videosTop returns the uploaded video with folder links',
         len(videosTop) >= 1 and
         videosTop[0].get('hash') == clipHash and
         videosTop[0].get('kind') == 'video' and
         videosTop[0].get('size') == len(CLIP) and
         videosTop[0].get('folderCount', 0) >= 1 and
         any(f.get('path') in ('ruchnaya-papka',
                               'ruchnaya-papka/nested')
             for f in videosTop[0].get('folders', [])), videosTop[:2])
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
shareFolder = albums.createFolder('', 'Шаринг', createdBy=1)
shareChild = albums.createFolder(shareFolder.path(), 'Подпапка',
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
         albums.folderByShareToken(token).path() == shareFolder.path() and
         albums.shareActive(albums.folderByShareToken(token)), token)
listed = albums.sharesList()
ck.check('sharesList contains the active share',
         any(row.get('token') == token and
             row.get('path') == shareFolder.path() and
             row.get('shareSubfolders') is True for row in listed), listed)
pf = albums.publicFolderDict(albums.folderByShareToken(token))
names = [p.get('name') for p in (pf.get('photos') or [])]
ck.check('public share of a public root shows only public non-foreign photos',
         'public.png' in names and 'private.png' not in names and
         'super.png' not in names and 'foreign.png' not in names,
         names)
ck.check('public share lists visible subfolders when subfolders=true',
         any(f.get('path') == shareChild.path()
             for f in (pf.get('folders') or [])), pf.get('folders'))
albums.updateFolder(shareFolder.path(), privacy='private')
pf2 = albums.publicFolderDict(albums.folderByShareToken(token))
names2 = [p.get('name') for p in (pf2.get('photos') or [])]
ck.check('private share root shows private photos but never superPrivate '
         'or foreign',
         'private.png' in names2 and 'super.png' not in names2 and
         'foreign.png' not in names2, names2)
albums.updateFolder(shareFolder.path(), privacy='public')
token2 = albums.shareEnable(shareFolder.path(), subfolders=False, userId=1)
pf3 = albums.publicFolderDict(albums.folderByShareToken(token2))
ck.check('share with subfolders=false hides child folders',
         pf3.get('folders') == [] and
         not albums.shareFolderVisible(
             albums.folderByShareToken(token2), shareChild), pf3)
# expired and disabled shares
f = albums.folderByShareToken(token2)
f.setShareExpired(int(time.time()) - 5)
f.saveMeta()
ck.check('expired share is inactive and its token stops working',
         not albums.shareActive(f))
try:
    albums.folderByShareToken(token2)
    expiredOk = False
except Exception as e:
    expiredOk = type(e).__name__ == 'FolderNotFound' and \
        'expired' in str(e)
ck.check('folderByShareToken reports an expired share', expiredOk)
disabled = albums.shareDisable(shareFolder.path())
ck.check('shareDisable clears the token and returns it',
         disabled == token2 and
         albums.folderByPath(shareFolder.path()).shareToken() is None and
         not albums.shareActive(albums.folderByPath(shareFolder.path())),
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
        s.foldersList = folders or []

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
        return s.foldersList


rightsFolder = albums.createFolder('', 'Права доступа', createdBy=7)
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
foreignFolder = albums.createFolder('', 'Чужая папка', createdBy=8)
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
hiddenFolder = albums.createFolder('', 'Скрытое', createdBy=7)
albums.updateFolder(hiddenFolder.path(), privacy='private')
hiddenPhoto = albums.uploadPhoto(hiddenFolder.path(), 'secret.png',
                                 PNG + b'secret', 'image/png', createdBy=7)
albums.updatePhotoMeta(hiddenPhoto.get('hash'), privacy='private')
ck.check('a private folder is hidden from a user without the right',
         other.visible(albums.folderByPath(hiddenFolder.path())) is False
         and other.hiddenCounts(albums.folderByPath(hiddenFolder.path()))
         .get('photos') == 1 and
         albums.Access(albums, FakeUser(8, canPrivate=True))
         .visible(albums.folderByPath(hiddenFolder.path())) is True,
         other.hiddenCounts(albums.folderByPath(hiddenFolder.path())))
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
albums.deleteFolder(rightsFolder.path())
albums.deleteFolder(hiddenFolder.path())
albums.deleteFolder(foreignFolder.path())

# ===== helpers that the API leans on =====

ck.section('storage helpers')
ck.check('tokenize splits text into lower case words',
         albums.tokenize('Привет, Мир! 2024') ==
         {'привет', 'мир', '2024'} and albums.tokenize('') == set())
ck.check('folder link helpers return blob hashes',
         albums.folders['ruchnaya-papka'].linkHash('photo1.jpg') ==
         manualHash and
         albums.folders['ruchnaya-papka'].linkHash('missing.jpg') is None
         and manualHash in albums.folders['ruchnaya-papka'].blobHashes())
emptyFolder = albums.createFolder('', 'Пустая для удаления', createdBy=1)
ck.check('an empty folder may be deleted without a confirmation',
         albums.folderCanDelete(emptyFolder.path()) is True)
albums.uploadPhoto(emptyFolder.path(), 'one.png', PNG, 'image/png',
                   createdBy=1)
ck.check('a folder with photos is not empty',
         albums.folderCanDelete(emptyFolder.path()) is False)
emptyFolder.setCreatedBy(5)
emptyFolder.saveMeta()
ck.check('setCreatedBy is stored in the folder metadata',
         read_json(os.path.join(emptyFolder.absPath(),
                                'metadata.json')).get('createdBy') == 5 and
         emptyFolder.createdBy() == 5)
albums.deleteFolder(emptyFolder.path())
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

# ===== final: summary after all operations =====

ck.section('final state')
finalSummary = albums.summary()
ck.check('summary still matches the physical storage',
         finalSummary.get('photos', {}).get('count') ==
         len(blobs.physical) and
         finalSummary.get('videos', {}).get('count') ==
         len(blobs.physicalVideo), finalSummary)

ck.finish('storage checks')
