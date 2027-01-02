# -*- coding: utf-8 -*-
# Extended HTTP API checks (features beyond tests/it_test.py):
# users/RBAC/privacy, folder operations, copy/move/delete links, upload
# limits and checks, search, public share filtering, audit log, status
# and restore links, archives visibility.
#
# Run: python3 tests/features_test.py
import hashlib
import gzip
import io
import json
import os
import re
import struct
import sys
import tempfile
import time
import zipfile
from urllib.parse import quote

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from testlib import (start_photoalbum, Checker, Client, read_bytes,
                     read_json, write_bytes, dir_names, wait_idle,
                     wait_archive)

WORK = os.environ.get('PA_TEST_WORK') or os.path.join(
    tempfile.gettempdir(), 'photoalbum_features_test')
PORT_DEFAULT = 18098
pa, PORT = start_photoalbum(WORK, port=None, startUi=True)
ck = Checker()
import exif_fixture as fx

with open(os.path.join(HERE, 'fixtures', 'test.png'), 'rb') as f:
    PNG = f.read()
with open(os.path.join(HERE, 'fixtures', 'test.jpg'), 'rb') as f:
    JPG = f.read()
with open(os.path.join(HERE, 'fixtures', 'clip.mp4'), 'rb') as f:
    CLIP = f.read()
STORAGE = os.path.join(WORK, 'storage')


def photoBytes(tag):
    # A distinct "PNG" with the same valid signature/IHDR; uploads and
    # metadata are checked by the parser, thumbnails are optional.
    return PNG + tag.encode('ascii')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def urlFolder(path=''):
    return '/api/folder' + (('?path=' + quote(path)) if path else '')


def urlUpload(path, name, dateFolder=False, parentPath=''):
    if dateFolder:
        return ('/api/folder/photo?createDateAlbum=1&parentPath=%s'
                '&name=%s' % (quote(parentPath), quote(name)))
    return ('/api/folder/photo?path=%s&name=%s' %
            (quote(path), quote(name)))


def getFolder(client, path=''):
    st, out = client.json('GET', urlFolder(path))
    return st, out.get('folder') or {}


def names(rows):
    return sorted([r.get('name') for r in (rows or [])])


def makeUser(login, name, password, options=None, isEnabled=True):
    body = {'login': login, 'name': name, 'password': password}
    if options is not None:
        body['options'] = options
    if not isEnabled:
        body['is_enabled'] = False
    st, out = admin.json('POST', '/api/users', body)
    return out.get('user') or {}, st, out


def loginAs(login, password):
    c = Client(PORT)
    st, out = c.login(login, password)
    return c, st, out


admin = Client(PORT)
st, out = admin.login('admin', 'admin')
ck.check('admin login', st == 200 and out.get('userInfo', {}).get(
    'isAdmin') is True, (st, out))

# ===== setup / static / auth / CSRF =====

ck.section('setup, static, auth and CSRF')
st, out = admin.json('GET', '/api/setup')
setup = out or {}
templates = setup.get('templates') or {}
cfg = setup.get('config') or {}
ck.check('setup returns config and templates',
         st == 200 and 'maxPhotoSize' in cfg and 'maxVideoSize' in cfg and
         cfg.get('syncRole') == 'server' and
         cfg.get('previewSize') == 1280 and cfg.get('thumbSize') == 320 and
         'mod_folder.html' in templates and 'photo_viewer.html' in templates
         and 'w_info_panel.html' in templates, list(cfg.keys()))
sample = templates.get('mod_folder.html') or ''
stripped = re.sub(r'<!--\s*(START|END)\s+BLOCK\s*:\s*\S+\s*-->', '',
                  sample)
ck.check('setup strips HTML comments but keeps block markers',
         '<!--' not in stripped and
         '<!-- START BLOCK:' in sample and
         '<!-- END BLOCK:' in sample, None)
st, hdrs, data = admin.req('GET', '/index.html')
ck.check('static index.html is served with security headers',
         st == 200 and b'<html' in data[:500].lower() and
         hdrs.get('x-content-type-options') == 'nosniff' and
         hdrs.get('x-frame-options') == 'SAMEORIGIN' and
         hdrs.get('referrer-policy') == 'same-origin', (st, hdrs))
st, hdrs, data = admin.req('GET', '/tpl/mod_folder.html')
ck.check('raw template file is served with markers',
         st == 200 and b'START BLOCK' in data and b'<!--' in data,
         (st, len(data)))
ck.check('template comments are stripped in /api/setup',
         'Folder header' not in sample and
         'START BLOCK' in sample and 'END BLOCK' in sample)
st, hdrs, data = admin.req('GET', '/../configs/photoalbum.conf')
ck.check('static path traversal is rejected', st == 404, (st, data[:80]))
st, hdrs, data = admin.req('GET', '/css/ui.css')
ck.check('css is served', st == 200 and 'text/css' in
         (hdrs.get('content-type') or ''), (st, hdrs))
st, hdrs, data = admin.req('GET', '/js/Ui.js')
ck.check('js is served', st == 200 and b'export' in data, (st, hdrs))

anon = Client(PORT)
st, out = anon.json('GET', '/api/folders')
ck.check('anonymous API request is 401', st == 401 and
         out.get('errCode') == 'authErr', (st, out))
st, out = anon.json('GET', '/api/status')
ck.check('anonymous status is 401', st == 401, (st, out))
# 17.17: the "Recently added" section needs a session too
st, out = anon.json('GET', '/api/recent')
ck.check('anonymous "recently added" is 401 (17.17)',
         st == 401 and out.get('errCode') == 'authErr', (st, out))
st, out = admin.json('GET', '/api/recent')
ck.check('the "recently added" page answers with a list (17.17)',
         st == 200 and isinstance(out.get('folders'), list), (st, out))
# 11.10: the panel "где ещё лежит это фото" - the folders of a file with
# their paths as breadcrumbs
st, out = anon.json('GET', '/api/photo/%s/folders' % ('a' * 64))
ck.check('the folders of a photo need a session (11.10)',
         st == 401 and out.get('errCode') == 'authErr', (st, out))
st, out = anon.json('GET', '/api/task')
ck.check('task state is open without auth',
         st == 200 and out.get('maintenance') is False, (st, out))
st, out = anon.json('POST', '/api/folder', {'name': 'x'},
                    csrf=False)
ck.check('POST without CSRF is 403', st == 403 and
         out.get('errCode') == 'csrf', (st, out))
st, out = anon.json('DELETE', '/api/media/%s' % ('a' * 64),
                    csrf=False)
ck.check('DELETE without CSRF is 403', st == 403 and
         out.get('errCode') == 'csrf', (st, out))
st, out = admin.json('POST', '/api/folder', {'name': 'x'},
                     csrf=False,
                     headers={'Origin': 'http://evil.example'})
ck.check('POST from a foreign Origin is 403', st == 403, (st, out))
st, out = anon.json('POST', '/api/login',
                    {'login': 'admin', 'password': 'wrong'}, csrf=False)
ck.check('wrong password is rejected',
         out.get('status') == 'error' and
         out.get('errCode') == 'userCredentialsErr', (st, out))
st, out = anon.json('POST', '/api/login', {}, csrf=False)
ck.check('login without fields is rejected',
         out.get('status') == 'error', (st, out))
st, out = admin.json('GET', '/api/user')
ck.check('admin user info is exposed without password',
         st == 200 and out.get('userInfo', {}).get('login') == 'admin' and
         'password' not in json.dumps(out), out)
st, hdrs, data = admin.req('GET', '/api/logout')
ck.check('logout succeeds', st == 200, (st, hdrs))
st, out = admin.json('GET', '/api/user')
ck.check('logged out session is 401', st == 401 and
         out.get('errCode') == 'authErr', (st, out))
st, out = admin.login('admin', 'admin')
ck.check('admin login again', st == 200, (st, out))

# ===== 18.1: one user on many devices at once =====

ck.section('18.1: the same user works from many devices at once')
phone = Client(PORT)
laptop = Client(PORT)
st1, out1 = phone.login('admin', 'admin')
st2, out2 = laptop.login('admin', 'admin')
ck.check('a second device of the same user logs in',
         st1 == 200 and st2 == 200 and
         phone.cookie and laptop.cookie and
         phone.cookie != laptop.cookie,
         (st1, st2, phone.cookie, laptop.cookie))
ck.check('both devices work at the same time',
         phone.json('GET', '/api/user')[0] == 200 and
         laptop.json('GET', '/api/user')[0] == 200 and
         phone.json('GET', '/api/status')[0] == 200 and
         laptop.json('GET', '/api/status')[0] == 200)
ck.check('the sessions of both devices are kept by the server',
         len([u for u in pa.users.list if u.login() == 'admin'][0]
             .sessions()) >= 3,
         len([u for u in pa.users.list if u.login() == 'admin'][0]
             .sessions()))
st, out = phone.json('GET', '/api/logout')
ck.check('a logout on one device keeps the other one logged in',
         st == 200 and phone.json('GET', '/api/user')[0] == 401 and
         laptop.json('GET', '/api/user')[0] == 200)
upper = Client(PORT)
st, out = upper.login('Admin', 'admin')
ck.check('the login is the same in any case and with spaces (18.1)',
         st == 200 and out.get('userInfo', {}).get('login') == 'admin',
         (st, out))
st, out = Client(PORT).login('admin ', 'admin')
ck.check('a trailing space in the login is not a mistake (18.1)',
         st == 200 and out.get('userInfo', {}).get('login') == 'admin',
         (st, out))
badPhone = Client(PORT)
badPhone.login('admin', 'wrong-1')
badDevice = ''
for i in range(6):
    st, hdrs, data = badPhone.req('POST', '/api/login',
                                 {'login': 'admin', 'password': 'wrong-%d' % i},
                                 csrf=False)
    out = json.loads(data.decode('utf-8'))
    if 'ph' in out.get('reason', '') or 'попыток' in out.get('reason', ''):
        break
ck.check('five failures on one device are answered in Russian (18.1)',
         out.get('status') == 'error' and 'попыток' in out.get('reason', ''),
         out)
fresh = Client(PORT)
st, out = fresh.login('admin', 'admin')
ck.check('a failed device does not block another device of the same user',
         st == 200 and out.get('userInfo', {}).get('login') == 'admin' and
         fresh.json('GET', '/api/user')[0] == 200, (st, out))
# 18.1: six devices log in at the very same moment: users.json is
# written atomically under the lock, so no session is lost and nobody
# gets an error
import threading
burst = [Client(PORT) for _ in range(6)]
burstResult = {}


def burstLogin(index, client):
    try:
        st, out = client.login('admin', 'admin')
        burstResult[index] = (st, out.get('userInfo', {}).get('login'))
    except Exception as e:
        burstResult[index] = (0, str(e))


burstJobs = [threading.Thread(target=burstLogin, args=(i, c))
             for i, c in enumerate(burst)]
for job in burstJobs:
    job.start()
for job in burstJobs:
    job.join()
ck.check('six devices log in at the same moment (18.1)',
         len(burstResult) == 6 and
         all(row == (200, 'admin') for row in burstResult.values()),
         burstResult)
ck.check('every one of them works at once (18.1)',
         all(c.json('GET', '/api/user')[0] == 200 for c in burst),
         [c.json('GET', '/api/user')[0] for c in burst])
onDisk = json.loads(open(os.path.join(STORAGE, 'users.json'),
                         encoding='utf-8').read())
adminRow = [u for u in onDisk['users'] if u['login'] == 'admin'][0]
ck.check('users.json keeps the sessions of all the devices (18.1)',
         len(adminRow.get('authCodes') or []) >= 8 and
         all(c.cookieStore().get('authCode') in
             [row.get('code') for row in adminRow['authCodes']]
             for c in burst),
         len(adminRow.get('authCodes') or []))

# ===== users and roles =====

# 17.17: a folder that just got files is the first row of the section
st, out = admin.json('POST', '/api/folder', {'name': 'Свежая',
                                             'parentPath': ''})
freshPath = (out.get('path') or '') if st == 200 else ''
st, hdrs, data = admin.req('POST', urlUpload(freshPath, 'brand-new.png'),
                           PNG + b'brand-new',
                           headers={'Content-Type': 'image/png'})
st, out = admin.json('GET', '/api/recent?limit=1&files=1')
recentRows = out.get('folders') or []
recentRow = recentRows[0] if recentRows else {}
ck.check('the "recently added" page shows the fresh folder with its file '
         '(17.17)',
         st == 200 and recentRow.get('path') == freshPath and
         len(recentRow.get('files') or []) == 1 and
         recentRow['files'][0].get('name') == 'brand-new.png' and
         recentRow['files'][0].get('createdByLogin') == 'admin' and
         isinstance(recentRow.get('breadcrumbs'), list) and
         recentRow.get('added') is not None,
         (st, out))

ck.section('users and roles')
st, out = admin.json('GET', '/api/users')
usersList = out.get('users') or []
ck.check('admin lists users without password hashes',
         st == 200 and len(usersList) >= 1 and
         'password' not in json.dumps(out), out)

aliceUser, st, out = makeUser('alice', 'Alice', 'alice-pass',
                              {'can_view_private': False})
bobUser, st2, out2 = makeUser('bob', 'Bob', 'bob-pass',
                              {'can_view_private': True, 'read_only': True})
carolUser, st3, out3 = makeUser('carol', 'Carol', 'carol-pass',
                                {'folders': []})
daveUser, st4, out4 = makeUser('dave', 'Dave', 'dave-pass', None)
ck.check('admin creates users with options',
         st == 200 and aliceUser.get('login') == 'alice' and
         st2 == 200 and bobUser.get('options', {}).get('read_only') is True
         and carolUser.get('options', {}).get('folders') == [] and
         daveUser.get('login') == 'dave',
         (st, out, st2, out2))
ck.check('user info does not expose password hash',
         'password' not in aliceUser and 'alice-pass' not in json.dumps(out))
alice, st, out = loginAs('alice', 'alice-pass')
bob, st, out = loginAs('bob', 'bob-pass')
carol, st, out = loginAs('carol', 'carol-pass')
dave, st, out = loginAs('dave', 'dave-pass')
ck.check('all created users can log in',
         alice.cookie != '' and bob.cookie != '' and
         carol.cookie != '' and dave.cookie != '')
st, out = alice.json('GET', '/api/users')
ck.check('non-admin cannot list users', st == 403 and
         out.get('errCode') == 'accessDenied', (st, out))
st, out = alice.json('POST', '/api/users',
                     {'login': 'x', 'name': 'X', 'password': 'x1234567'})
ck.check('non-admin cannot create users', st == 403, (st, out))
st, out = admin.json('POST', '/api/users',
                     {'login': 'alice', 'name': 'A2', 'password': 'p1234567'})
ck.check('duplicate login is rejected', out.get('status') == 'error',
         (st, out))
st, out = admin.json('POST', '/api/users',
                     {'login': '', 'name': 'N', 'password': 'p1234567'})
ck.check('empty login is rejected', out.get('status') == 'error',
         (st, out))
st, out = admin.json('POST', '/api/users',
                     {'login': 'gen', 'name': 'Generated'})
generated = out.get('password')
ck.check('user without a password gets a generated one',
         st == 200 and bool(generated), (st, out))
genClient, st, out = loginAs('gen', generated)
ck.check('generated password works', st == 200, (st, out))

aliceId = aliceUser.get('id')
st, out = admin.json('POST', '/api/user/update',
                     {'id': aliceId, 'name': 'Alice Updated',
                      'login': 'alice2'})
ck.check('user update changes name and login',
         st == 200 and out.get('user', {}).get('login') == 'alice2' and
         out.get('user', {}).get('name') == 'Alice Updated', (st, out))
st, out = alice.json('GET', '/api/user')
ck.check('existing session survives a name/login update',
         st == 200 and out.get('userInfo', {}).get('login') == 'alice2',
         (st, out))
st, out = admin.json('POST', '/api/user/update',
                     {'id': aliceId, 'is_enabled': False})
ck.check('disabled user sessions are cleared',
         st == 200 and out.get('user', {}).get('is_enabled') is False)
st, out = alice.json('GET', '/api/user')
ck.check('disabled user is unauthorized', st == 401, (st, out))
st, out = loginAs('alice2', 'alice-pass')[0].json('GET', '/api/user')
ck.check('disabled user cannot log in', st == 401, (st, out))
st, out = admin.json('POST', '/api/user/update',
                     {'id': aliceId, 'is_enabled': True})
ck.check('user can be enabled back', st == 200, (st, out))
alice, st, out = loginAs('alice2', 'alice-pass')
ck.check('enabled user can log in again', st == 200, (st, out))
st, out = alice.json('POST', '/api/user/password',
                     {'oldPassword': 'wrong', 'newPassword': 'new-pass'})
ck.check('wrong current password is rejected',
         out.get('errCode') == 'userCredentialsErr', (st, out))
st, out = alice.json('POST', '/api/user/password',
                     {'oldPassword': 'alice-pass',
                      'newPassword': 'alice-new'})
ck.check('user changes own password', st == 200, (st, out))
st, out = alice.json('GET', '/api/user')
ck.check('own session survives a password change', st == 200, (st, out))
st, out = loginAs('alice2', 'alice-pass')[0].json('GET', '/api/user')
ck.check('old password no longer logs in', st == 401, (st, out))
alice2, st, out = loginAs('alice2', 'alice-new')
ck.check('new password logs in', st == 200, (st, out))
alice = alice2
st, out = admin.json('POST', '/api/user/update',
                     {'id': aliceId, 'password': 'reset-pass'})
ck.check('admin resets a user password', st == 200, (st, out))
st, out = alice.json('GET', '/api/user')
ck.check('password reset ends the user sessions', st == 401, (st, out))
alice, st, out = loginAs('alice2', 'reset-pass')
ck.check('user logs in with the reset password', st == 200, (st, out))
# last administrator cannot be demoted/deleted, cannot delete yourself
adminId = 1
st, out = admin.json('POST', '/api/user/update',
                     {'id': adminId, 'options': {'is_admin': False}})
ck.check('last administrator cannot be demoted', st == 403 and
         out.get('errCode') == 'accessDenied', (st, out))
st, out = admin.json('POST', '/api/user/delete', {'id': adminId})
ck.check('administrator cannot delete self', out.get('status') == 'error',
         (st, out))
st, out = admin.json('POST', '/api/user/delete', {'id': 99000})
ck.check('deleting an unknown user is notFound', st == 404, (st, out))
genId = 0
st, out = admin.json('GET', '/api/users')
for row in out.get('users') or []:
    if row.get('login') == 'gen':
        genId = row.get('id')
st, out = admin.json('POST', '/api/user/delete', {'id': genId})
ck.check('admin deletes a user', st == 200, (st, out))
st, out = genClient.json('GET', '/api/user')
ck.check('deleted user session is invalid', st == 401, (st, out))
# show_superprivate is an admin option
st, out = alice.json('POST', '/api/user/superprivate', {'value': False})
ck.check('non-admin cannot toggle show_superprivate', st == 403,
         (st, out))
st, out = admin.json('POST', '/api/user/superprivate', {'value': False})
ck.check('admin toggles show_superprivate',
         st == 200 and out.get('userInfo', {}).get('show_superprivate')
         is False, (st, out))
st, out = admin.json('POST', '/api/user/superprivate', {'value': True})
ck.check('admin restores show_superprivate',
         st == 200 and out.get('userInfo', {}).get('show_superprivate')
         is True, (st, out))

# ===== folders, uploads and privacy setup =====

ck.section('folders, uploads and privacy setup')
st, out = admin.json('POST', '/api/folder',
                     {'name': 'Публичная', 'description': 'Публичная папка',
                      'tags': ['nature', 'test']})
pubPath = out.get('path')
ck.check('create public folder via API',
         st == 200 and pubPath == 'publichnaya' and
         out.get('folder', {}).get('name') == 'Публичная' and
         out.get('folder', {}).get('description') == 'Публичная папка',
         (st, out))
st, out = admin.json('POST', '/api/folder',
                     {'name': 'Подпапка', 'parentPath': pubPath})
subPath = out.get('path')
ck.check('create subfolder', st == 200 and subPath ==
         'publichnaya/podpapka', (st, out))
st, out = admin.json('POST', '/api/folder', {'name': 'Приватная',
                                             'parentPath': ''})
privPath = out.get('path')
st, out = admin.json('POST', '/api/folder/update',
                     {'path': privPath, 'privacy': 'private'})
ck.check('folder privacy is changed by admin',
         st == 200 and out.get('folder', {}).get('privacy') == 'private',
         (st, out))
st, out = admin.json('POST', '/api/folder', {'name': 'Секретная'})
supPath = out.get('path')
st, out = admin.json('POST', '/api/folder/update',
                     {'path': supPath, 'privacy': 'superPrivate'})
ck.check('superPrivate folder is set',
         st == 200 and out.get('folder', {}).get('privacy') ==
         'superPrivate', (st, out))
st, out = admin.json('POST', '/api/folder', {'name': 'Другая'})
otherPath = out.get('path')
st, out = admin.json('POST', '/api/folder',
                     {'name': 'Приватная', 'parentPath': ''})
ck.check('duplicate folder name makes a unique path',
         st == 200 and out.get('path') == 'privatnaya-2', (st, out))
st, out = admin.json('POST', '/api/folder', {'name': '   '})
ck.check('empty folder name is rejected', out.get('status') == 'error',
         (st, out))
st, out = admin.json('POST', '/api/folder',
                     {'name': 'X', 'parentPath': 'no-such-folder'})
ck.check('creating a folder in a missing parent is notFound',
         st == 404, (st, out))

uploads = {}


def upload(client, path, name, data=PNG, mime='image/png'):
    st, out = client.json('POST', urlUpload(path, name), data,
                          headers={'Content-Type': mime})
    return st, out


st, out = upload(admin, pubPath, 'pub.png', photoBytes('pub'))
uploads['pub'] = out.get('hash')
ck.check('upload photo to public folder',
         st == 200 and out.get('kind') == 'photo' and
         out.get('hash') == sha(photoBytes('pub')), (st, out))
st, out = upload(admin, subPath, 'sub.png', photoBytes('sub'))
uploads['sub'] = out.get('hash')
st, out = upload(admin, pubPath, 'pub_private.png', photoBytes('priv'))
uploads['pub_private'] = out.get('hash')
st, out = admin.json('POST', '/api/photo/update',
                     {'hash': uploads['pub_private'],
                      'privacy': 'private'})
ck.check('photo privacy is changed by admin',
         st == 200 and out.get('photo', {}).get('privacy') == 'private',
         (st, out))
st, out = upload(admin, privPath, 'priv.png', photoBytes('private'))
uploads['priv'] = out.get('hash')
st, out = upload(admin, supPath, 'sup.png', photoBytes('super'))
uploads['sup'] = out.get('hash')
st, out = upload(admin, otherPath, 'other.png', photoBytes('other'))
uploads['other'] = out.get('hash')
st, out = upload(admin, pubPath, 'clip.mp4', CLIP, 'video/mp4')
uploads['video'] = out.get('hash')
ck.check('upload video to public folder',
         st == 200 and out.get('kind') == 'video' and
         out.get('duration', 0) > 1.5 and out.get('poster'),
         (st, out))
# alice uploads a photo into the public folder (foreign media for a share)
st, out = upload(alice, pubPath, 'foreign.png', photoBytes('foreign'))
uploads['foreign'] = out.get('hash')
ck.check('alice uploads a photo to the public folder',
         st == 200 and out.get('hash') == sha(photoBytes('foreign')),
         (st, out))
# carol is restricted to the public folder only
st, out = admin.json('POST', '/api/user/update',
                     {'id': carolUser.get('id'),
                      'options': {'folders': [pubPath]}})
ck.check('carol gets a folder scope',
         st == 200 and out.get('user', {}).get('options', {}).get(
             'folders') == [pubPath], (st, out))
st, out = admin.json('POST', '/api/folder/update',
                     {'path': pubPath, 'description':
                      'Публичная папка: nature и test'})
ck.check('folder description update', st == 200, (st, out))

# ===== visibility and permissions =====

ck.section('visibility, privacy and permissions')
st, out = alice.json('GET', '/api/folders')
alicePaths = sorted([r.get('path') for r in (out.get('folders') or [])])
ck.check('alice does not see private/superPrivate folders',
         st == 200 and pubPath in alicePaths and subPath in alicePaths and
         privPath not in alicePaths and supPath not in alicePaths and
         otherPath in alicePaths, alicePaths)
st, out = alice.json('GET', urlFolder(privPath))
ck.check('private folder is notFound for alice', st == 404 and
         out.get('errCode') == 'notFound', (st, out))
st, out = alice.json('GET', urlFolder(supPath))
ck.check('superPrivate folder is notFound for alice', st == 404,
         (st, out))
st, pubFolder = getFolder(alice, pubPath)
st, out = alice.json('GET', '/api/folder?path=')
rootAlice = out.get('folder') or {}
ck.check('root folder list excludes hidden folders for alice',
         pubPath in [r.get('path') for r in rootAlice.get('folders', [])]
         and privPath not in [r.get('path')
                              for r in rootAlice.get('folders', [])] and
         supPath not in [r.get('path')
                         for r in rootAlice.get('folders', [])])
ck.check('alice sees only public photos in the folder',
         'pub.png' in names(pubFolder.get('photos')) and
         'pub_private.png' not in names(pubFolder.get('photos')) and
         'foreign.png' in names(pubFolder.get('photos')) and
         'clip.mp4' in names(pubFolder.get('videos')), pubFolder)
ck.check('hidden content is counted but not enumerated for a user',
         pubFolder.get('hiddenContent') is True and
         pubFolder.get('hiddenPhotos') is None and
         pubFolder.get('canCreate') is True and
         pubFolder.get('readOnly') is False, pubFolder)
st, out = alice.json('GET', '/api/media/%s/info' % uploads['pub_private'])
ck.check('private photo info is notFound for alice', st == 404, (st, out))
st, hdrs, data = alice.req('GET', '/api/media/%s' % uploads['pub_private'])
ck.check('private photo bytes are notFound for alice', st == 404,
         (st, hdrs))
st, out = alice.json('GET', '/api/media/%s/info' % uploads['pub'])
ck.check('public photo info is available to alice',
         st == 200 and out.get('hash') == uploads['pub'] and
         out.get('width') == 16 and out.get('height') == 16 and
         out.get('folders') and 'exif' in out and 'video' not in out,
         (st, out))

# bob: can_view_private + read_only
st, out = bob.json('GET', urlFolder(privPath))
ck.check('bob with can_view_private sees a private folder',
         st == 200 and out.get('folder', {}).get('readOnly') is True,
         (st, out))
st, out = bob.json('GET', '/api/media/%s/info' % uploads['pub_private'])
ck.check('bob sees a private photo', st == 200, (st, out))
st, pubFolderBob = getFolder(bob, pubPath)
ck.check('bob sees the private photo in the folder list',
         'pub_private.png' in names(pubFolderBob.get('photos')),
         pubFolderBob)
st, out = bob.json('POST', '/api/folder',
                   {'name': 'bob-dir', 'parentPath': ''})
ck.check('read-only user cannot create a folder', st == 403 and
         out.get('errCode') == 'accessDenied', (st, out))
st, out = upload(bob, pubPath, 'bob.png', photoBytes('bob'))
ck.check('read-only user cannot upload', st == 403 and
         out.get('errCode') == 'accessDenied', (st, out))
st, out = bob.json('POST', '/api/photo/update',
                   {'hash': uploads['pub'], 'description': 'hack'})
ck.check('read-only user cannot edit photo meta', st == 403, (st, out))
st, out = bob.json('POST', '/api/folder/photo/delete',
                   {'path': pubPath, 'linkName': 'pub.png'})
ck.check('read-only user cannot delete a link', st == 403, (st, out))
st, out = bob.json('POST', '/api/folder/photos/copy',
                   {'path': pubPath, 'targetPath': otherPath,
                    'linkNames': ['pub.png']})
ck.check('read-only user cannot copy photos', st == 403, (st, out))

# admin superprivate toggle hides the superPrivate folder
st, out = admin.json('POST', '/api/user/superprivate', {'value': False})
st, out = admin.json('GET', urlFolder(supPath))
ck.check('admin with show_superprivate=false does not see the folder',
         st == 404, (st, out))
st, out = admin.json('GET', '/api/media/%s/info' % uploads['sup'])
ck.check('admin with show_superprivate=false cannot open the photo',
         st == 404, (st, out))
st, out = admin.json('POST', '/api/user/superprivate', {'value': True})
st, out = admin.json('GET', urlFolder(supPath))
ck.check('admin with show_superprivate=true sees the folder again',
         st == 200, (st, out))

# carol: folder scope only
st, out = carol.json('GET', '/api/folders')
carolPaths = sorted([r.get('path') for r in (out.get('folders') or [])])
ck.check('carol sees only her scope',
         st == 200 and pubPath in carolPaths and subPath in carolPaths and
         otherPath not in carolPaths and privPath not in carolPaths,
         carolPaths)
st, out = carol.json('GET', urlFolder(otherPath))
ck.check('carol cannot open a folder outside her scope',
         st == 404, (st, out))
st, out = upload(carol, pubPath, 'carol.png', photoBytes('carol'))
ck.check('carol can upload into her allowed folder',
         st == 200 and out.get('kind') == 'photo', (st, out))
uploads['carol'] = out.get('hash')
st, out = upload(carol, otherPath, 'carol2.png', photoBytes('carol2'))
ck.check('carol cannot upload outside her scope', st == 404, (st, out))
st, out = carol.json('POST', '/api/folder', {'name': 'root-dir'})
ck.check('restricted user cannot create at the root', st == 403,
         (st, out))
st, out = carol.json('POST', '/api/folder',
                     {'name': 'carol-dir', 'parentPath': pubPath})
carolDir = out.get('path')
ck.check('restricted user can create inside an allowed folder',
         st == 200 and carolDir == pubPath + '/carol-dir', (st, out))
st, out = carol.json('POST', '/api/folder/update',
                     {'path': pubPath, 'description': 'hack'})
ck.check('restricted user cannot modify a folder she does not own',
         st == 403, (st, out))
st, out = carol.json('POST', '/api/folder/update',
                     {'path': carolDir, 'description': 'моя папка'})
ck.check('carol can modify her own folder', st == 200, (st, out))
st, out = carol.json('POST', '/api/photo/update',
                     {'hash': uploads['carol'], 'description': 'my photo'})
ck.check('carol can edit her own photo', st == 200, (st, out))
st, out = carol.json('POST', '/api/photo/update',
                     {'hash': uploads['pub'], 'description': 'hack'})
ck.check('carol cannot edit another user photo', st == 403, (st, out))
st, out = carol.json('POST', '/api/photo/update',
                     {'hash': uploads['carol'], 'privacy': 'private'})
ck.check('non-admin cannot change photo privacy', st == 403, (st, out))

# dave: own folder, sharing and ownership
st, out = dave.json('POST', '/api/folder',
                    {'name': 'dave-dir', 'parentPath': pubPath})
daveDir = out.get('path')
st, out = upload(dave, daveDir, 'dave.png', photoBytes('dave'))
uploads['dave'] = out.get('hash')
ck.check('dave creates his own folder and photo',
         st == 200 and daveDir == pubPath + '/dave-dir' and
         out.get('kind') == 'photo', (st, out))
st, out = dave.json('POST', '/api/folder/share',
                    {'path': pubPath, 'subfolders': True})
ck.check('dave cannot share the admin folder', st == 403 and
         out.get('errCode') == 'accessDenied', (st, out))
st, out = dave.json('POST', '/api/folder/share',
                    {'path': daveDir, 'subfolders': True})
ck.check('dave shares his own folder', st == 200 and
         len(out.get('shareToken') or '') == 32, (st, out))
daveToken = out.get('shareToken')
st, out = dave.json('POST', '/api/folder/share',
                    {'path': daveDir, 'enable': False})
ck.check('dave closes his own share',
         st == 200 and out.get('shareActive') is False, (st, out))
st, out = admin.json('POST', '/api/folder/share',
                     {'path': supPath, 'subfolders': True})
ck.check('superPrivate folder cannot be shared', st == 403, (st, out))
st, out = admin.json('POST', '/api/folder/share',
                     {'path': 'no-such-folder', 'subfolders': True})
ck.check('sharing a missing folder is notFound', st == 404, (st, out))

# admin hidden content confirmation
st, out = admin.json('POST', '/api/folder', {'name': 'Смешанная'})
mixPath = out.get('path')
st, out = upload(admin, mixPath, 'mix_public.png', photoBytes('mixpub'))
mixPubHash = out.get('hash')
st, out = upload(admin, mixPath, 'mix_super.png', photoBytes('mixsup'))
mixSupHash = out.get('hash')
admin.json('POST', '/api/photo/update',
           {'hash': mixSupHash, 'privacy': 'superPrivate'})
admin.json('POST', '/api/user/superprivate', {'value': False})
st, out = admin.json('POST', '/api/folder/delete', {'path': mixPath})
ck.check('deleting a folder with hidden content needs confirmation',
         out.get('errCode') == 'confirmRequired', (st, out))
st, out = admin.json('POST', '/api/folder/delete',
                     {'path': mixPath, 'force': 1})
ck.check('force deletes a folder with hidden content', st == 200,
         (st, out))
st, out = admin.json('GET', urlFolder(mixPath))
ck.check('deleted folder is gone', st == 404, (st, out))
admin.json('POST', '/api/user/superprivate', {'value': True})

# ===== folder operations and link transfers =====

ck.section('folder operations and transfers')
st, out = admin.json('POST', '/api/folder', {'name': 'Операции'})
opsPath = out.get('path')
st, out = admin.json('POST', '/api/folder/update',
                     {'path': opsPath, 'name': 'Переименована',
                      'description': 'desc', 'tags': ['a', 'b']})
renamedPath = out.get('path')
ck.check('folder update renames and moves the folder',
         st == 200 and renamedPath == 'pereimenovana' and
         out.get('moved') is True and
         out.get('folder', {}).get('description') == 'desc' and
         out.get('folder', {}).get('tags') == ['a', 'b'], (st, out))
st, out = admin.json('POST', '/api/folder/update',
                     {'path': renamedPath, 'description': 'updated'})
ck.check('folder update without rename keeps the path',
         st == 200 and out.get('path') == renamedPath and
         out.get('moved') is False, (st, out))
st, out = admin.json('POST', '/api/folder/update',
                     {'path': renamedPath, 'parentPath': otherPath})
movedPath = out.get('path')
ck.check('folder update moves a folder into another parent',
         st == 200 and movedPath == otherPath + '/' + renamedPath and
         out.get('moved') is True and
         out.get('folder', {}).get('breadcrumbs', [{}])[-1].get('path')
         == movedPath, (st, out))
st, out = admin.json('POST', '/api/folder/update',
                     {'path': renamedPath, 'name': '   '})
ck.check('folder update rejects an empty name',
         out.get('status') == 'error', (st, out))
# 13.4.7: the upload of the client goes into a temporary folder of the
# root, and "Далее" renames it and moves it in ONE request
st, out = admin.json('POST', '/api/folder',
                     {'parentPath': '', 'name': '_временно_01.01.2026_10-00'})
tempPath = out.get('path')
ck.check('the temporary folder of the upload is made in the root',
         st == 200 and tempPath and '/' not in tempPath and
         out.get('folder', {}).get('name') == '_временно_01.01.2026_10-00',
         (st, out))
st, out = admin.json('POST', urlUpload(tempPath, 'temp.png'), PNG,
                     headers={'Content-Type': 'image/png'})
ck.check('a file goes into the temporary folder',
         st == 200 and out.get('status') == 'ok', (st, out))
st, out = admin.json('POST', '/api/folder/update',
                     {'path': tempPath, 'name': 'Отпуск 2026',
                      'parentPath': otherPath})
donePath = out.get('path')
ck.check('"Далее" renames and moves the temporary folder at once '
         '(13.4.7)',
         st == 200 and donePath == otherPath + '/otpusk-2026' and
         out.get('moved') is True and
         out.get('folder', {}).get('name') == 'Отпуск 2026', (st, out))
st, out = admin.json('GET', '/api/folder?path=%s' % donePath)
ck.check('the uploaded file is inside the renamed folder',
         st == 200 and
         any(p.get('name') == 'temp.png'
             for p in out.get('folder', {}).get('photos', [])), (st, out))
st, out = admin.json('POST', '/api/folder',
                     {'parentPath': '', 'name': '_временно_02.01.2026_10-00'})
tempPath2 = out.get('path')
st, out = admin.json('POST', '/api/folder/update',
                     {'path': tempPath2, 'parentPath': otherPath,
                      'dateTitle': True})
ck.check('"Далее" with an empty name gives the folder the date title '
         '(13.4.7)',
         st == 200 and out.get('path', '').startswith(otherPath + '/') and
         re.match(r'^\d\d\.\d\d\.\d{4} \d\d:\d\d',
                  out.get('folder', {}).get('name', '')), (st, out))
st, out = admin.json('POST', '/api/folder/update',
                     {'path': movedPath, 'parentPath': movedPath})
ck.check('folder cannot be moved into itself',
         out.get('status') == 'error', (st, out))
st, out = admin.json('POST', '/api/folder/update',
                     {'path': 'no-such-folder', 'description': 'x'})
ck.check('folder update of a missing folder is notFound', st == 404,
         (st, out))
# date folder and createDateAlbum upload
st, out = admin.json('POST', '/api/folder/date', {})
datePath = out.get('path')
ck.check('POST /api/folder/date creates a dated folder',
         st == 200 and datePath and
         re.match(r'^\d\d\.\d\d\.\d{4} \d\d:\d\d', out.get('folder', {})
                  .get('name', '')), (st, out))
st, out = admin.json('POST',
                     urlUpload('', 'date_file.png', dateFolder=True,
                               parentPath=pubPath),
                     photoBytes('datefile'),
                     headers={'Content-Type': 'image/png'})
ck.check('upload with createDateAlbum makes a folder and stores the file',
         st == 200 and out.get('path', '').startswith(pubPath + '/') and
         out.get('kind') == 'photo' and
         re.match(r'^\d\d\.\d\d\.\d{4} \d\d:\d\d',
                  out.get('folder', {}).get('name', '')), (st, out))
# the pages used to send the flag as createDateFolder: that name must
# keep working (a page kept in the browser cache keeps sending it)
st, out = admin.json('POST',
                     '/api/folder/photo?createDateFolder=1&parentPath=%s'
                     '&name=date_old.png' % quote(pubPath),
                     photoBytes('datefileold'),
                     headers={'Content-Type': 'image/png'})
ck.check('upload with the old createDateFolder flag still works',
         st == 200 and out.get('path', '').startswith(pubPath + '/') and
         out.get('kind') == 'photo' and
         re.match(r'^\d\d\.\d\d\.\d{4} \d\d:\d\d',
                  out.get('folder', {}).get('name', '')), (st, out))
# 13.4.3: the folder of the upload is named by the typed album name; an
# empty name keeps the folder of the date and the time
st, out = admin.json(
    'POST',
    '/api/folder/photo?createDateAlbum=1&parentPath=%s&name=named.png'
    '&albumName=%s' % (quote(pubPath), quote('Отпуск 2024')),
    photoBytes('namedfile'), headers={'Content-Type': 'image/png'})
ck.check('upload with albumName makes the folder with that name',
         st == 200 and out.get('kind') == 'photo' and
         out.get('folder', {}).get('name') == 'Отпуск 2024' and
         out.get('path', '').startswith(pubPath + '/') and
         out.get('path', '').endswith('/otpusk-2024'), (st, out))
st, out = admin.json(
    'POST',
    '/api/folder/photo?createDateAlbum=1&parentPath=%s&name=noname.png'
    '&albumName=%s' % (quote(pubPath), quote('   ')),
    photoBytes('nonamefile'), headers={'Content-Type': 'image/png'})
ck.check('an empty album name keeps the folder of the date (13.4.3)',
         st == 200 and
         re.match(r'^\d\d\.\d\d\.\d{4} \d\d:\d\d',
                  out.get('folder', {}).get('name', '')), (st, out))
# copy/move via API
st, out = admin.json('POST', '/api/folder', {'name': 'Источник'})
srcPath = out.get('path')
st, out = admin.json('POST', '/api/folder', {'name': 'Цель'})
dstPath = out.get('path')
st, out = upload(admin, srcPath, 'one.png', photoBytes('one'))
h1 = out.get('hash')
st, out = upload(admin, srcPath, 'two.png', photoBytes('two'))
h2 = out.get('hash')
st, out = admin.json('POST', '/api/folder/photos/copy',
                     {'path': srcPath, 'targetPath': dstPath,
                      'linkNames': ['one.png']})
ck.check('copy photos via API creates a link in the target',
         st == 200 and out.get('copied') == 1 and
         out.get('links') == ['one.png'] and
         'one.png' in names((getFolder(admin, dstPath)[1]).get('photos'))
         and 'one.png' in names((getFolder(admin, srcPath)[1]).get('photos')),
         (st, out))
st, out = admin.json('POST', '/api/folder/photos/copy',
                     {'path': srcPath, 'targetPath': dstPath,
                      'linkNames': ['one.png']})
ck.check('copy photos is idempotent for an existing blob',
         st == 200 and out.get('copied') == 0 and
         out.get('skipped') == ['one.png'], (st, out))
# 17.18: copying a photo into the folder where it already is changes
# nothing: no error, no second link to the same blob
st, out = admin.json('POST', '/api/folder/photos/copy',
                     {'path': srcPath, 'targetPath': srcPath,
                      'linkNames': ['one.png']})
srcPhotos = names((getFolder(admin, srcPath)[1]).get('photos'))
ck.check('copy into the same folder is skipped, not an error (17.18)',
         st == 200 and out.get('copied') == 0 and
         out.get('moved') == 0 and
         out.get('skipped') == ['one.png'] and
         srcPhotos.count('one.png') == 1 and
         len([n for n in srcPhotos if n.startswith('one')]) == 1,
         (st, out, srcPhotos))
st, out = admin.json('POST', '/api/folder/photos/copy',
                     {'path': srcPath, 'targetPath': dstPath,
                      'linkNames': ['one.png']})
dstPhotos = names((getFolder(admin, dstPath)[1]).get('photos'))
ck.check('a second copy of the same blob into a folder is skipped too '
         '(17.18)',
         st == 200 and out.get('copied') == 0 and
         out.get('skipped') == ['one.png'] and
         dstPhotos.count('one.png') == 1, (st, out, dstPhotos))
st, out = admin.json('POST', '/api/folder/photos/move',
                     {'path': srcPath, 'targetPath': dstPath,
                      'linkNames': ['two.png']})
ck.check('move photos via API moves the link',
         st == 200 and out.get('moved') == 1 and
         'two.png' not in names((getFolder(admin, srcPath)[1])
                                .get('photos')) and
         'two.png' in names((getFolder(admin, dstPath)[1]).get('photos')),
         (st, out))
st, out = admin.json('POST', '/api/folder/photos/move',
                     {'path': srcPath, 'targetPath': dstPath,
                      'linkNames': []})
ck.check('transfer without link names is rejected',
         out.get('status') == 'error', (st, out))
st, out = admin.json('POST', '/api/folder/photos/copy',
                     {'path': srcPath, 'targetPath': 'no-such',
                      'linkNames': ['one.png']})
ck.check('transfer to a missing folder is notFound', st == 404, (st, out))
st, out = admin.json('POST', '/api/folder/photos/copy',
                     {'path': srcPath, 'targetPath': dstPath,
                      'linkNames': ['missing.png']})
ck.check('transfer of a missing link is notFound', st == 404, (st, out))
# delete a link only
st, out = upload(admin, otherPath, 'link_del.png', photoBytes('linkdel'))
linkDelHash = out.get('hash')
st, out = admin.json('POST', '/api/folder/photo/delete',
                     {'path': otherPath, 'linkName': 'link_del.png'})
ck.check('photo link delete removes the link from the folder',
         st == 200 and 'link_del.png' not in
         names((getFolder(admin, otherPath)[1]).get('photos')), (st, out))
st, out = admin.json('GET', '/api/media/%s/info' % linkDelHash)
ck.check('a blob with no links is not accessible via info',
         st == 404, (st, out))
st, out = admin.json('POST', '/api/folder/photo/delete',
                     {'path': otherPath, 'linkName': 'missing.png'})
ck.check('deleting a missing link is notFound', st == 404, (st, out))

# photo meta/tags and media delete
st, out = upload(admin, otherPath, 'meta.png', photoBytes('meta'))
metaHash = out.get('hash')
st, out = admin.json('POST', '/api/photo/update',
                     {'hash': metaHash, 'description': 'Описание фото',
                      'tags': ['tag1', 'tag2', 'tag1'],
                      'origName': 'renamed.png'})
ck.check('photo update stores description, tags and origName',
         st == 200 and out.get('photo', {}).get('description') ==
         'Описание фото' and
         out.get('photo', {}).get('tags') == ['tag1', 'tag2'] and
         out.get('photo', {}).get('origName') == 'renamed.png',
         (st, out))
st, out = admin.json('GET', '/api/photo/%s/folders' % metaHash)
ck.check('photo folders endpoint lists the folder',
         st == 200 and any(f.get('path') == otherPath
                           for f in out.get('folders', [])), (st, out))
ck.check('every folder of the panel carries its breadcrumbs (11.10)',
         all(isinstance(f.get('breadcrumbs'), list) and
             f['breadcrumbs'] and
             f['breadcrumbs'][-1].get('path') == f['path'] and
             f['breadcrumbs'][-1].get('name')
             for f in out.get('folders', [])),
         out.get('folders'))
st, out = admin.json('POST', '/api/photos/tags',
                     {'hashes': [metaHash, h1, 'bad'], 'tags': ['bulk']})
ck.check('bulk tags update visible hashes and skip invalid ones',
         st == 200 and out.get('updated') == 2 and
         (pa.albums.blobs.meta(h1).get('tags') == ['bulk']), (st, out))
st, out = admin.json('GET', '/api/media/%s/info' % metaHash)
ck.check('media info reflects photo meta updates',
         st == 200 and out.get('description') == 'Описание фото' and
         out.get('tags') == ['bulk'], (st, out))
st, out = admin.json('POST', '/api/photo/update',
                     {'hash': metaHash, 'privacy': 'private'})
ck.check('admin changes photo privacy', st == 200 and
         out.get('photo', {}).get('privacy') == 'private', (st, out))
st, out = alice.json('GET', '/api/media/%s/info' % metaHash)
ck.check('privacy change hides the photo from alice', st == 404,
         (st, out))
st, out = admin.json('POST', '/api/photo/update',
                     {'hash': metaHash, 'privacy': 'public'})
# media delete
st, out = admin.json('DELETE', '/api/media/%s' % metaHash)
ck.check('media delete without confirm needs confirmation',
         out.get('errCode') == 'confirmRequired' and
         otherPath in (out.get('reason') or ''), (st, out))
st, out = admin.json('DELETE', '/api/media/%s?confirm=1' % metaHash)
ck.check('media delete with confirm removes the blob and links',
         st == 200 and out.get('hash') == metaHash and
         out.get('links', 0) >= 1 and
         not any(p.get('url') == metaHash for p in
                 (getFolder(admin, otherPath)[1]).get('photos') or [])
         and not os.path.isfile(os.path.join(
             STORAGE, 'blob_photo', '%s.png' % metaHash)), (st, out))
st, out = alice.json('DELETE', '/api/media/%s?confirm=1' % h1)
ck.check('non-admin cannot delete media', st == 403, (st, out))
st, out = admin.json('DELETE', '/api/media/%s?confirm=1' % ('f' * 64))
ck.check('media delete of an unknown hash is notFound', st == 404,
         (st, out))

# ===== uploads: check, limits, sanitizing, types =====

ck.section('uploads: check, limits and sanitizing')
st, out = admin.json('POST', '/api/upload/check',
                     {'name': 'x.png', 'size': 100, 'parentPath': pubPath})
ck.check('upload/check photo has quota/free fields',
         st == 200 and out.get('ok') is True and
         out.get('kind') == 'photo' and 'freeSpace' in out and
         'maxSize' in out and out.get('quotaLeft') is None, (st, out))
st, out = admin.json('POST', '/api/upload/check',
                     {'name': 'x.mp4', 'size': 100, 'parentPath': pubPath})
ck.check('upload/check video reports quota fields',
         st == 200 and out.get('ok') is True and
         out.get('kind') == 'video' and 'quota' in out and
         'quotaLeft' in out, (st, out))
st, out = admin.json('POST', '/api/upload/check',
                     {'name': 'x.png', 'size': 100,
                      'parentPath': 'missing'})
ck.check('upload/check missing parent is notFound', st == 404, (st, out))
st, out = bob.json('POST', '/api/upload/check',
                   {'name': 'x.png', 'size': 100, 'parentPath': pubPath})
ck.check('upload/check for read-only user is denied', st == 403,
         (st, out))
maxPhoto = pa.conf.photoalbum['maxPhotoSize']
pa.conf.photoalbum['maxPhotoSize'] = 10
st, out = admin.json('POST', '/api/upload/check',
                     {'name': 'x.png', 'size': 100, 'parentPath': pubPath})
ck.check('upload/check reports tooLarge',
         out.get('ok') is False and out.get('reason') == 'tooLarge',
         (st, out))
st, out = upload(admin, pubPath, 'toolarge.png', PNG)
ck.check('upload over maxPhotoSize is rejected with 413',
         st == 413 and out.get('errCode') == 'tooLarge', (st, out))
pa.conf.photoalbum['maxPhotoSize'] = maxPhoto

reserve = pa.conf.photoalbum['minFreeDiskSpace']
pa.conf.photoalbum['minFreeDiskSpace'] = 10 ** 18
st, out = admin.json('POST', '/api/upload/check',
                     {'name': 'x.png', 'size': 100, 'parentPath': pubPath})
ck.check('upload/check reports not enough disk space',
         out.get('ok') is False and
         out.get('reason') in ('noFreeSpace', 'notEnoughDisk'),
         (st, out))
pa.conf.photoalbum['minFreeDiskSpace'] = reserve

st, out = upload(admin, pubPath, '../evil.png', photoBytes('evil'))
ck.check('upload path traversal in the name is sanitized',
         st == 200 and out.get('name') == 'evil.png' and
         os.path.islink(os.path.join(STORAGE, 'albums', pubPath,
                                     'evil.png')) and
         not os.path.exists(os.path.join(STORAGE, 'albums', 'evil.png')),
         (st, out))
st, out = upload(admin, pubPath, 'not_really.jpg', photoBytes('mismatch'))
mismatchHash = out.get('hash')
st, out = admin.json('GET', '/api/media/%s/info' % mismatchHash)
ck.check('content type wins over the file extension',
         st == 200 and out.get('mime') == 'image/png' and
         out.get('kind') == 'photo', (st, out))
st, hdrs, data = admin.req('GET', '/api/media/%s' % mismatchHash)
ck.check('media Content-Type is sniffed from content',
         st == 200 and hdrs.get('content-type') == 'image/png', (st, hdrs))
st, hdrs, data = admin.req(
    'GET', '/api/media/%s?download=1&name=my%%20photo' % mismatchHash)
ck.check('download disposition carries the requested name',
         st == 200 and 'attachment' in
         (hdrs.get('content-disposition') or '') and
         'my%20photo' in (hdrs.get('content-disposition') or ''),
         (st, hdrs))
st, out = upload(admin, pubPath, 'bad.txt', b'plain text',
                 'text/plain')
ck.check('unsupported upload type is 415',
         st == 415 and out.get('errCode') == 'unsupportedType', (st, out))
st, out = upload(admin, 'missing-folder', 'x.png', PNG)
ck.check('upload into a missing folder is notFound', st == 404, (st, out))
st, out = upload(admin, pubPath, 'dup_other.png', photoBytes('pub'))
ck.check('duplicate upload in another folder reuses the blob',
         st == 200 and out.get('duplicate') is True and
         out.get('hash') == uploads['pub'], (st, out))
st, out = admin.json('POST', '/api/upload/check',
                     {'name': 'dup_other.png', 'size': len(photoBytes('pub')),
                      'parentPath': pubPath})
ck.check('upload/check does not reject an existing duplicate',
         out.get('ok') is True and out.get('kind') == 'photo', (st, out))

# media/video details
st, out = admin.json('GET', '/api/media/%s/info' % uploads['video'])
ck.check('video info carries the video block and no exif',
         st == 200 and out.get('kind') == 'video' and
         (out.get('video') or {}).get('container') == 'mp4' and
         (out.get('video') or {}).get('codec') == 'h264' and
         (out.get('video') or {}).get('width') == 320 and
         'exif' not in out, (st, out))
st, hdrs, data = admin.req('GET', '/api/poster/%s' % uploads['video'])
ck.check('video poster is a JPEG', st == 200 and
         hdrs.get('content-type') == 'image/jpeg' and
         data[:2] == b'\xff\xd8', (st, hdrs))
st, hdrs, data = admin.req('GET', '/api/poster/%s' % uploads['pub'])
ck.check('photo has no poster', st == 404, (st, hdrs))
st, hdrs, data = admin.req('GET', '/api/photo/%s' % uploads['pub'])
ck.check('photo endpoint returns the original bytes',
         st == 200 and data == photoBytes('pub') and
         hdrs.get('content-type') == 'image/png', (st, hdrs))
st, hdrs, data = admin.req('GET', '/api/media/%s?size=thumb' %
                           uploads['video'])
ck.check('video thumb returns the poster',
         st == 200 and hdrs.get('content-type') == 'image/jpeg' and
         data[:2] == b'\xff\xd8', (st, hdrs))
st, hdrs, data = admin.req('GET', '/api/media/%s?size=thumb' %
                           uploads['pub'])
ck.check('photo thumb returns an image',
         st == 200 and hdrs.get('content-type') in
         ('image/jpeg', 'image/png') and len(data) > 20, (st, hdrs))

# ===== search =====

ck.section('search')
st, out = admin.json('POST', '/api/photo/update',
                     {'hash': uploads['video'], 'description':
                      'Видео с высоты: уникальный-токен',
                      'tags': ['sky-video']})
ck.check('video meta can be updated for search', st == 200, (st, out))
st, out = admin.json('GET', '/api/search?q=' + quote('публичная'))
ck.check('search finds folders by description',
         st == 200 and any(r.get('path') == pubPath
                           for r in out.get('folders', [])), (st, out))
st, out = admin.json('GET', '/api/search?q=' + quote('УНИКАЛЬНЫЙ-ТОКЕН'))
ck.check('search is case-insensitive and finds a video by description',
         st == 200 and any(r.get('hash') == uploads['video']
                           for r in out.get('videos', [])) and
         out.get('videosTotal', 0) >= 1, (st, out))
st, out = admin.json('GET', '/api/search?q=sky-video')
ck.check('search finds by tag',
         st == 200 and any(r.get('hash') == uploads['video']
                           for r in out.get('videos', [])), (st, out))
st, out = admin.json('GET', '/api/search?q=' + quote('Публичная'))
ck.check('search result has totals and pagination fields',
         st == 200 and 'total' in out and 'foldersTotal' in out and
         'photosTotal' in out and 'videosTotal' in out and
         'media' in out, out)
st, out = admin.json('GET', '/api/search?q=' + quote('Публичная') +
                     '&limit=1&offset=0')
ck.check('search respects limit and keeps totals',
         st == 200 and len(out.get('folders', [])) <= 1 and
         out.get('foldersTotal', 0) >= 1, out)
st, out = alice.json('GET', '/api/search?q=' + quote('Приватная'))
ck.check('search excludes a private folder from alice',
         st == 200 and not [r for r in out.get('folders', [])
                            if r.get('path') == privPath], out)
st, out = carol.json('GET', '/api/search?q=' + quote('Другая'))
ck.check('search respects the folder scope',
         st == 200 and not [r for r in out.get('folders', [])
                            if r.get('path') == otherPath], out)
st, out = admin.json('GET', '/api/search?q=')
ck.check('empty search returns visible objects',
         st == 200 and out.get('total', 0) >= 1, out)

# 15.5: the existing tags and the search by a tag
st, out = admin.json('POST', '/api/photo/update',
                     {'hash': uploads['video'], 'tags': 'Ночь, sky-video'})
ck.check('photo tags are saved', st == 200, (st, out))
st, out = admin.json('GET', '/api/tags')
tagRows = (out or {}).get('tags') or []
tagNames = [r.get('name') for r in tagRows]
ck.check('GET /api/tags lists the existing tags with counts',
         st == 200 and 'sky-video' in tagNames and
         'Ночь' in tagNames and
         all(isinstance(r.get('count'), int) and r.get('count') >= 1
             for r in tagRows) and
         tagNames == sorted(tagNames, key=lambda t: t.lower()),
         (st, tagRows))
st, out = admin.json('GET', '/api/search?tag=' + quote('ночь'))
ck.check('GET /api/search?tag= finds the objects with that tag '
         '(case-insensitive)',
         st == 200 and any(r.get('hash') == uploads['video']
                           for r in out.get('videos', [])) and
         out.get('tag') == 'ночь', (st, out))
st, out = admin.json('GET', '/api/search?q=' + quote('#НОЧЬ'))
ck.check('a query "#tag" of the search box is a tag search',
         st == 200 and out.get('tag') == 'НОЧЬ' and
         any(r.get('hash') == uploads['video']
             for r in out.get('videos', [])), (st, out))
st, out = admin.json('GET', '/api/tags')
beforeTags = len((out or {}).get('tags') or [])
st, out = admin.json('POST', '/api/photo/update',
                     {'hash': uploads['video'],
                      'tags': 'ночь, НОЧЬ, Sky-Video'})
ck.check('the same tag in another case is not added twice',
         st == 200 and out.get('photo', {}).get('tags') ==
         ['ночь', 'Sky-Video'], (st, out))
st, out = admin.json('GET', '/api/tags')
ck.check('a differently cased tag does not make a new row',
         st == 200 and len((out or {}).get('tags') or []) == beforeTags,
         (beforeTags, out))
st, out = admin.json('POST', '/api/photo/update',
                     {'hash': uploads['video'], 'tags': 'sky-video'})

# ===== public share =====

ck.section('public share')
st, out = admin.json('POST', '/api/folder/share',
                     {'path': pubPath, 'subfolders': True})
pubToken = out.get('shareToken')
ck.check('admin enables a public share',
         st == 200 and len(pubToken or '') == 32 and
         out.get('shareActive') is True and
         out.get('shareSubfolders') is True, (st, out))
st, out = anon.json('GET', '/api/share/%s' % pubToken)
shareRoot = out.get('folder') or {}
ck.check('public share shows public photos and video only',
         st == 200 and 'pub.png' in names(shareRoot.get('photos')) and
         'pub_private.png' not in names(shareRoot.get('photos')) and
         'foreign.png' not in names(shareRoot.get('photos')) and
         'clip.mp4' in names(shareRoot.get('videos')) and
         any(f.get('path') == subPath for f in
             (shareRoot.get('folders') or [])), shareRoot)
st, out = anon.json('GET', '/api/share/%s?path=podpapka' % pubToken)
shareChild = out.get('folder') or {}
ck.check('public share navigates into a subfolder',
         st == 200 and 'sub.png' in names(shareChild.get('photos')) and
         shareChild.get('breadcrumbs', [{}])[-1].get('name') ==
         'Подпапка', (st, out))
# 13.4: the shared folder tells how many subfolders it has (the share
# page shows "N фото · M видео · K подпапок" in the header)
ck.check('the public folder rows keep the author of the file private '
         '(11.2)',
         st == 200 and shareRoot.get('photos') and
         all('createdByLogin' not in row
             for row in (shareRoot.get('photos') or []) +
             (shareRoot.get('videos') or [])),
         (shareRoot.get('photos') or [])[:1])
ck.check('the public folder JSON carries the number of subfolders',
         shareRoot.get('childCount') == len(shareRoot.get('folders') or []) and
         shareRoot.get('childCount', 0) >= 1 and
         shareChild.get('childCount') == 0,
         (shareRoot.get('childCount'), shareChild.get('childCount')))
# 20.x: the cover of a subfolder is a public url of the share token:
# the share page opens without a session cookie (outside the home
# network), so a personal /api/media/ url would answer 401
shareFolders = shareRoot.get('folders') or []
shareCover = shareFolders[0].get('cover') if shareFolders else ''
ck.check('share folder covers are public urls of the share token',
         bool(shareCover) and
         shareCover.startswith('/api/share/%s/' % pubToken) and
         '/api/media/' not in shareCover, shareCover)
coverPath = shareCover.split('?')[0] if shareCover else ''
st, hdrs, data = anon.req('GET', coverPath + '?size=thumb') \
    if coverPath else (0, {}, b'')
ck.check('a share folder cover loads without a session cookie',
         st == 200 and hdrs.get('content-type', '').startswith('image/'),
         (st, hdrs))
st, hdrs, data = anon.req('GET', '/api/media/%s?size=thumb' %
                          uploads['pub'])
ck.check('a personal media url stays closed without a session',
         st == 401, (st, hdrs))
st, out = anon.json('GET', '/api/share/%s?path=podpapka' % pubToken)
childCrumbs = ((out.get('folder') or {}).get('breadcrumbs') or [])
ck.check('share breadcrumbs start at the shared folder title',
         len(childCrumbs) == 2 and
         childCrumbs[0].get('name') == 'Публичная' and
         childCrumbs[0].get('path') == '' and
         childCrumbs[1].get('name') == 'Подпапка' and
         childCrumbs[1].get('path') == 'podpapka', childCrumbs)
st, hdrs, data = anon.req('GET', '/s/%s' % pubToken)
ck.check('public share page is HTML',
         st == 200 and b'<html' in data[:500].lower(), (st, hdrs))
st, hdrs, data = anon.req('GET', '/s/%s/podpapka' % pubToken)
ck.check('public share page for a subfolder is HTML',
         st == 200 and b'<html' in data[:500].lower(), (st, hdrs))
st, hdrs, data = anon.req('GET', '/api/share/%s/photo/%s' %
                          (pubToken, uploads['pub']))
ck.check('public photo endpoint returns the photo',
         st == 200 and data == photoBytes('pub') and
         hdrs.get('content-type') == 'image/png', (st, hdrs))
st, hdrs, data = anon.req('GET', '/api/share/%s/media/%s' %
                          (pubToken, uploads['video']),
                          headers={'Range': 'bytes=0-99'})
ck.check('public video supports Range',
         st == 206 and data == CLIP[:100], (st, hdrs))
st, hdrs, data = anon.req('GET', '/api/share/%s/poster/%s' %
                          (pubToken, uploads['video']))
ck.check('public poster is accessible',
         st == 200 and data[:2] == b'\xff\xd8', (st, hdrs))
st, hdrs, data = anon.req('GET', '/api/share/%s/photo/%s' %
                          (pubToken, uploads['pub_private']))
ck.check('private photo is hidden in a public share',
         st == 404, (st, hdrs))
st, hdrs, data = anon.req('GET', '/api/share/%s/photo/%s' %
                          (pubToken, uploads['foreign']))
ck.check('foreign media is hidden in a public share',
         st == 404, (st, hdrs))
st, out = anon.json('GET', '/api/share/%s' % ('0' * 32))
ck.check('unknown share token is notFound', st == 404, (st, out))
# share archive contains only visible photos
st, out = anon.json('POST', '/api/share/%s/archive' % pubToken,
                    {'kind': 'photos', 'subfolders': True})
shareArchive = (out.get('archive') or {}).get('id')
ck.check('share archive request is accepted',
         st == 200 and bool(shareArchive), (st, out))
row = wait_archive(anon, shareArchive, token=pubToken)
ck.check('share archive is ready', row.get('state') == 'ready', row)
st, hdrs, data = anon.req('GET', '/api/share/%s/archive/%s/download' %
                          (pubToken, shareArchive))
znames = zipfile.ZipFile(io.BytesIO(data)).namelist() \
    if st == 200 and data[:2] == b'PK' else []
ck.check('share archive contains visible files and not hidden ones',
         st == 200 and any(n.endswith('pub.png') for n in znames) and
         not any(n.endswith('pub_private.png') for n in znames) and
         not any(n.endswith('foreign.png') for n in znames), znames)
st, out = anon.json('DELETE',
                    '/api/share/%s/archive/%s' % (pubToken, shareArchive))
ck.check('share archive can be deleted', st == 200, (st, out))

# share with subfolders=false
st, out = admin.json('POST', '/api/folder/share',
                     {'path': pubPath, 'subfolders': True})
ck.check('active share keeps its settings', st == 200 and
         out.get('shareToken') == pubToken, (st, out))
st, out = admin.json('POST', '/api/folder/share',
                     {'path': pubPath, 'enable': False})
ck.check('admin closes the share', st == 200 and
         out.get('shareActive') is False, (st, out))
st, out = admin.json('POST', '/api/folder/share',
                     {'path': pubPath, 'subfolders': False})
pubToken2 = out.get('shareToken')
ck.check('share can be re-enabled without subfolders',
         st == 200 and pubToken2 and pubToken2 != pubToken, (st, out))
st, out = anon.json('GET', '/api/share/%s' % pubToken2)
shareRoot2 = out.get('folder') or {}
ck.check('subfolders=false hides child folders',
         st == 200 and shareRoot2.get('folders') == [], shareRoot2)
st, out = anon.json('GET', '/api/share/%s?path=podpapka' % pubToken2)
ck.check('subfolders=false makes a child path notFound', st == 404,
         (st, out))
st, hdrs, data = anon.req('GET', '/api/share/%s/media/%s' %
                          (pubToken2, uploads['sub']))
ck.check('subfolders=false hides child media', st == 404, (st, hdrs))
st, out = dave.json('POST', '/api/share/close', {'path': pubPath})
ck.check('a user cannot close a foreign share', st == 404, (st, out))
st, out = admin.json('POST', '/api/share/close', {'path': pubPath})
ck.check('admin closes the share via share/close',
         st == 200 and out.get('closed') is True, (st, out))
st, out = anon.json('GET', '/api/share/%s' % pubToken2)
ck.check('closed share token is notFound', st == 404, (st, out))
st, out = admin.json('GET', '/api/shares')
ck.check('shares list has no closed shares',
         not [r for r in out.get('shares', []) if r.get('token') in
              (pubToken, pubToken2)], out)
# 13.4: the address of a shared folder comes as clickable breadcrumbs
st, out = admin.json('POST', '/api/folder/share',
                     {'path': pubPath, 'subfolders': True})
pathToken = out.get('shareToken')
st, out = admin.json('GET', '/api/shares')
shareRows = out.get('shares') or []
ck.check('a shared folder row carries the clickable breadcrumbs (13.4)',
         any(r.get('path') == pubPath and
             isinstance(r.get('breadcrumbs'), list) and
             [c.get('name') for c in r.get('breadcrumbs') or []] and
             r['breadcrumbs'][-1].get('path') == pubPath and
             r['breadcrumbs'][-1].get('name') == 'Публичная'
             for r in shareRows), shareRows)
st, out = admin.json('POST', '/api/share/close', {'path': pubPath})
ck.check('the share of the breadcrumbs check is closed again',
         st == 200 and out.get('closed') is True, (st, out))

# ===== audit =====

ck.section('audit')
st, out = admin.json('GET', '/api/audit?limit=5')
ck.check('audit returns entries, total and paging',
         st == 200 and len(out.get('entries', [])) <= 5 and
         out.get('total', 0) >= 5 and out.get('limit') == 5 and
         out.get('offset') == 0, (st, {k: out.get(k) for k in
                                       ('total', 'limit', 'offset')}))
st, out = admin.json('GET', '/api/audit?action=folderCreate&limit=100')
ck.check('audit filters by action',
         st == 200 and out.get('entries') and
         all(e.get('action') == 'folderCreate'
             for e in out.get('entries', [])), (st, out.get('entries', [])[:1]))
st, out = admin.json('GET', '/api/audit?action=login&userId=1&limit=50')
ck.check('audit filters by user',
         st == 200 and out.get('entries') and
         all(e.get('action') == 'login' and e.get('userId') == 1
             for e in out.get('entries', [])), (st, out.get('entries', [])[:1]))
st, out = admin.json('GET', '/api/audit?limit=2&offset=2')
ck.check('audit paging offset works',
         st == 200 and len(out.get('entries', [])) <= 2, (st, out))
st, out = alice.json('GET', '/api/audit')
ck.check('non-admin cannot read the audit log', st == 403, (st, out))
auditPath = os.path.join(STORAGE, 'audit.log')
auditText = read_bytes(auditPath).decode('utf-8', 'replace')
lines = [ln for ln in auditText.splitlines() if ln.strip()]
parsed = []
for line in lines:
    try:
        parsed.append(json.loads(line))
    except Exception:
        parsed.append(None)
ck.check('audit.log is valid JSON lines',
         bool(parsed) and all(isinstance(x, dict) for x in parsed),
         [x for x in parsed if x is None][:2])
ck.check('audit contains the expected actions',
         any(e.get('action') == 'folderCreate' for e in parsed) and
         any(e.get('action') == 'photoUpload' for e in parsed) and
         any(e.get('action') == 'folderShareEnable' for e in parsed))
ck.check('audit never stores passwords',
         'alice-pass' not in auditText and
         'reset-pass' not in auditText and
         'alice-new' not in auditText)

# ===== status, restore links and archives =====

ck.section('status, restore links and archives')
st, out = admin.json('GET', '/api/status')
ck.check('status has all sections for an admin',
         st == 200 and all(k in out for k in (
             'task', 'lastSync', 'summary', 'busy', 'disk', 'videosTop',
             'heavyFolders', 'archives', 'shares', 'sync', 'security')),
         list(out.keys()))
ck.check('status summary counts storage and folders',
         out.get('summary', {}).get('photos', {}).get('count') ==
         len(pa.albums.blobs.physical) and
         out.get('summary', {}).get('folderCount', 0) >= 1 and
         isinstance(out.get('summary', {}).get('warnings'), list),
         out.get('summary'))
# 17.10: a warning about a bad file in albums/ carries its full path
badFolder = sorted(pa.albums.albums.keys())[0]
badPath = os.path.join(pa.albums.dirPath(), badFolder, 'bad-file.txt')
write_bytes(badPath, b'not media')
pa.albums.actualize()
st, out = admin.json('GET', '/api/status')
badRows = [w for w in (out.get('summary', {}).get('warnings') or [])
           if 'bad-file.txt' in (w.get('text') or '')]
ck.check('a status warning about a bad file has its full path',
         len(badRows) == 1 and badRows[0].get('path') == badPath and
         os.path.isabs(badRows[0].get('path')) and
         badRows[0].get('code') == 'actualize' and
         badRows[0].get('level') == 'warning', badRows)
os.remove(badPath)
pa.albums.actualize()
st, out = admin.json('GET', '/api/status')
ck.check('the warning goes away with the bad file',
         not [w for w in (out.get('summary', {}).get('warnings') or [])
              if 'bad-file.txt' in (w.get('text') or '')])
ck.check('status security events include the failed login',
         any(e.get('kind') in ('loginFail', 'loginBlocked')
             for e in (out.get('security', {}).get('events') or [])),
         out.get('security'))
st, out = alice.json('GET', '/api/status')
ck.check('status is available to users without the security block',
         st == 200 and 'summary' in out and 'security' not in out,
         (st, list(out.keys())))
# 19.10: behind a reverse proxy with TLS the session cookie is Secure
cookieClient = Client(PORT)
st, hdrs, data = cookieClient.req('POST', '/api/login',
                                  {'login': 'admin', 'password': 'admin'},
                                  headers={'X-Forwarded-Proto': 'https'})
ck.check('19.10: X-Forwarded-Proto=https makes the cookie Secure',
         st == 200 and 'secure' in (hdrs.get('set-cookie') or '').lower(),
         (st, hdrs.get('set-cookie')))
cookieClient2 = Client(PORT)
st, hdrs, data = cookieClient2.req('POST', '/api/login',
                                   {'login': 'admin', 'password': 'admin'})
ck.check('19.10: a plain request keeps the cookie without Secure',
         st == 200 and 'secure' not in (hdrs.get('set-cookie') or '').lower(),
         (st, hdrs.get('set-cookie')))
# 19.10: the public address of the site comes with the setup
st, out = admin.json('GET', '/api/setup?v=current')
ck.check('19.10: setup carries an empty publicUrl by default',
         st == 200 and ((out or {}).get('config') or {}).get('publicUrl') ==
         '', ((out or {}).get('config') or {}).get('publicUrl'))
savedPublic = pa.conf.photoalbum.get('web_public_url')
pa.conf.photoalbum['web_public_url'] = 'https://album.sr90.org/'
st, out = admin.json('GET', '/api/setup?v=current')
ck.check('19.10: setup gives the public address of the site to the pages',
         st == 200 and ((out or {}).get('config') or {}).get('publicUrl') ==
         'https://album.sr90.org',
         ((out or {}).get('config') or {}).get('publicUrl'))
if savedPublic is None:
    pa.conf.photoalbum.pop('web_public_url', None)
else:
    pa.conf.photoalbum['web_public_url'] = savedPublic
st, out = admin.json('POST', '/api/status/sync')
ck.check('sync is disabled on the server role',
         out.get('status') == 'error' and
         out.get('errCode') == 'syncDisabled', (st, out))
# 29.12: the button «Удалить все видео» is the client's one
st, out = admin.json('POST', '/api/status/videos/delete')
ck.check('29.12: deleting all videos is refused on the server role',
         st == 403 and out.get('errCode') == 'accessDenied', (st, out))
st, out = alice.json('POST', '/api/status/videos/delete')
ck.check('29.12: a user without the administrator rights cannot delete '
         'all the videos', st == 403, (st, out))

# 13.10: several servers of sync.conf: the list comes with /api/setup,
# the request names the server to synchronise with
st, out = admin.json('GET', '/api/setup?v=current')
ck.check('setup carries the list of the sync servers',
         st == 200 and isinstance(
             ((out or {}).get('config') or {}).get('syncServers'), list) and
         ((out or {}).get('config') or {}).get('syncRole') == 'server',
         ((out or {}).get('config') or {}).get('syncServers'))
savedSyncConf = pa.conf.photoalbum.get('sync')
pa.conf.photoalbum['sync'] = {
    'sr90_local': {'role': 'client', 'host': '127.0.0.1', 'user': 'u',
                   'port': '22', 'storagePath': '/storage/photo_album',
                   'localPath': '', 'sshKey': '',
                   'allowDownloadVideo': False, 'lockTimeout': 60,
                   'lockInterval': 20, 'excludes': []},
    'sr90': {'role': 'client', 'host': '192.168.0.3', 'user': 'u',
             'port': '22', 'storagePath': '', 'localPath': '',
             'sshKey': '', 'allowDownloadVideo': False,
             'lockTimeout': 60, 'lockInterval': 20, 'excludes': []}}
st, out = admin.json('GET', '/api/setup?v=current')
cfgServers = ((out or {}).get('config') or {}).get('syncServers') or []
ck.check('a client config lists its servers in the setup',
         st == 200 and
         (out.get('config') or {}).get('syncRole') == 'client' and
         [r.get('name') for r in cfgServers] == ['sr90_local', 'sr90'] and
         cfgServers[0].get('configured') is True and
         cfgServers[1].get('configured') is False and
         (out.get('config') or {}).get('syncDefault') == 'sr90_local',
         cfgServers)
st, out = admin.json('POST', '/api/status/sync', {'server': 'nope'})
ck.check('sync with an unknown server name is rejected',
         out.get('status') == 'error' and
         out.get('errCode') in ('syncNotConfigured', 'syncDisabled') and
         'nope' in str(out.get('reason') or ''), (st, out))
st, out = admin.json('POST', '/api/status/sync', {'server': 'sr90'})
ck.check('sync with an unconfigured server is refused',
         out.get('status') == 'error' and
         out.get('errCode') == 'syncNotConfigured', (st, out))
pa.conf.photoalbum['sync'] = savedSyncConf
st, out = admin.json('POST', '/api/status/sync', {'server': 'nope'})
ck.check('sync on the server role reports the disabled sync',
         out.get('errCode') == 'syncDisabled', (st, out))

# 13.9: the sync client asks for the actualization over HTTP
st, out = admin.json('POST', '/api/actualize/request', {})
ck.check('the actualize request needs the key of the storage',
         st == 403 and out.get('errCode') == 'accessDenied', (st, out))
st, out = admin.json('POST', '/api/actualize/request', {},
                     headers={'X-Actualize-Key': 'wrong-key'})
ck.check('a wrong actualize key is rejected',
         st == 403 and out.get('errCode') == 'accessDenied', (st, out))
from ExternalChanges import ExternalChanges
keyFile = pa.externalChanges.keyPath()
keyData = read_json(keyFile)
ck.check('the storage keeps the actualize key and the site address',
         os.path.isfile(keyFile) and len(keyData.get('key') or '') == 32
         and keyData.get('port') == PORT and
         keyData.get('scheme') in ('http', 'https') and
         (os.stat(keyFile).st_mode & 0o077) == 0, keyData)
keyClient = Client(PORT)
st, out = keyClient.json('POST', '/api/actualize/request', {},
                         headers={'X-Actualize-Key': keyData['key']})
ck.check('the right key starts the actualization',
         st == 200 and (out.get('task') or {}).get('name') == 'actualize',
         (st, out))
wait_idle(admin, 60)
# 13.9: the request file is taken at the next HTTP request, no timer
reqFile = pa.externalChanges.requestPath()
with open(reqFile, 'w', encoding='utf-8') as f:
    f.write('1')
st, out = anon.json('GET', '/api/task')
ck.check('an HTTP request picks up the actualize request file',
         st == 200 and not os.path.isfile(reqFile) and
         out.get('maintenance') is True, (st, out, os.path.isfile(reqFile)))
wait_idle(admin, 60)
st, out = alice.json('POST', '/api/status/sync')
ck.check('non-admin cannot start sync', st == 403, (st, out))
# restore a deliberately removed link from tree.json
linkName = 'pub.png'
linkAbs = os.path.join(STORAGE, 'albums', pubPath, linkName)
ck.check('link exists before the restore test', os.path.islink(linkAbs))
os.remove(linkAbs)
st, out = admin.json('POST', '/api/status/restore')
ck.check('restore task starts', st == 200 and out.get('task'),
         (st, out))
idle = wait_idle(admin)
st, out = admin.json('GET', '/api/status')
ck.check('restore task finishes as done',
         st == 200 and (out.get('task') or {}).get('state') == 'done' and
         (out.get('task') or {}).get('name') == 'restore' and
         (out.get('task') or {}).get('result', {}).get('restored', 0) >= 1,
         out.get('task'))
ck.check('removed symmetric link is restored on disk',
         os.path.islink(linkAbs) and os.path.exists(linkAbs))
# archives: admin creates, alice creates own, bob cannot download it
st, out = admin.json('POST', '/api/archive',
                     {'kind': 'photos', 'path': pubPath,
                      'subfolders': True})
archA = (out.get('archive') or {}).get('id')
row = wait_archive(admin, archA)
ck.check('admin photo archive is ready',
         row.get('state') == 'ready' and row.get('name', '').endswith('.zip')
         and row.get('canDownload') is True, row)
st, hdrs, data = admin.req('GET', '/api/archive/%s/download' % archA)
znamesA = zipfile.ZipFile(io.BytesIO(data)).namelist() \
    if st == 200 and data[:2] == b'PK' else []
ck.check('admin archive contains photos',
         st == 200 and any(n.endswith('pub.png') for n in znamesA),
         znamesA)
st, out = alice.json('POST', '/api/archive',
                     {'kind': 'photos', 'path': pubPath,
                      'subfolders': True})
archAlice = (out.get('archive') or {}).get('id')
ck.check('user can create an archive of a visible folder',
         st == 200 and bool(archAlice), (st, out))
row = wait_archive(alice, archAlice)
ck.check('user archive is ready and visible to its owner',
         row.get('state') == 'ready' and row.get('canDownload') is True,
         row)
st, hdrs, data = alice.req('GET', '/api/archive/%s/download' % archAlice)
znamesAlice = zipfile.ZipFile(io.BytesIO(data)).namelist() \
    if st == 200 and data[:2] == b'PK' else []
ck.check('user archive excludes hidden private photos',
         st == 200 and any(n.endswith('pub.png') for n in znamesAlice)
         and not any(n.endswith('pub_private.png') for n in znamesAlice),
         znamesAlice)
st, out = bob.json('GET', '/api/archive/%s' % archAlice)
ck.check('another user does not see a foreign archive',
         st == 404, (st, out))
st, hdrs, data = bob.req('GET', '/api/archive/%s/download' % archAlice)
ck.check('another user cannot download a foreign archive',
         st == 404, (st, hdrs))
st, out = admin.json('POST', '/api/archive',
                     {'kind': 'bad', 'path': pubPath})
ck.check('invalid archive kind is rejected',
         st == 400 and out.get('errCode') == 'badRequest', (st, out))
st, out = admin.json('POST', '/api/archive',
                     {'kind': 'photos', 'path': 'no-such-folder'})
ck.check('archive of a missing folder is notFound', st == 404,
         (st, out))
st, out = admin.json('DELETE', '/api/archive/%s' % archA)
ck.check('archive can be deleted', st == 200, (st, out))
st, out = admin.json('GET', '/api/archive/%s/download' % archA)
ck.check('deleted archive download is notFound', st == 404, (st, out))

# ===== 17.10: the site is closed while a client synchronizes =====

ck.section('sync lock over HTTP')
import time as _time

# The server sees a client sync through the .cache/sync.lock file the
# client puts there; the watcher (ExternalChanges.tick) reads it every
# couple of seconds, here the check is called directly to keep the
# test fast
lockPath = os.path.join(pa.albums.cacheDirPath(), 'sync.lock')


def writeLockFile(data):
    with open(lockPath, 'w', encoding='utf-8') as f:
        json.dump(data, f)


st, out = admin.json('POST', '/api/folder/share',
                     {'path': pubPath, 'subfolders': True})
lockToken = out.get('shareToken')
writeLockFile({'until': int(_time.time()) + 60,
                  'started': int(_time.time()),
                  'title': 'Синхронизация с клиентом',
                  'host': 'test-pc'})
pa.externalChanges.checkSyncLock()
st, out = admin.json('GET', '/api/folders')
ck.check('the site answers 503 maintenance while the lock is fresh',
         st == 503 and out.get('errCode') == 'maintenance', (st, out))
st, out = anon.json('GET', '/api/task')
ck.check('the task window gets the client sync lock',
         st == 200 and out.get('maintenance') is True and
         out.get('mine') is False and out.get('canStop') is False and
         # 17.22: a stranger is not told what is going on
         (out.get('task') or {}) == {'state': 'running'}, (st, out))
st, out = admin.json('POST', '/api/task/stop')
ck.check('a client sync lock cannot be stopped from the site',
         st != 200 or out.get('status') != 'ok', (st, out))
st, out = anon.json('GET', '/api/share/%s' % lockToken)
ck.check('share content stays open while a long task closes the site '
         '(17.21)',
         st == 200 and out.get('status') == 'ok' and
         out.get('folder', {}).get('name'), (st, out))
st, hdrs, data = anon.req('GET', '/s/%s' % lockToken)
ck.check('the public share page itself stays open while the site is busy '
         '(17.21)',
         st == 200, st)
st, out = anon.json('GET', '/api/folders')
ck.check('the private routes are still closed for the public (17.21)',
         st == 503 and out.get('errCode') == 'maintenance', (st, out))
# 17.10: the lock lives by its heartbeat (ttl from the moment the file
# came): an old file means the client is gone and the site opens
writeLockFile({'until': int(_time.time()) - 1, 'ttl': 60,
               'started': int(_time.time()) - 60})
old = _time.time() - 120
os.utime(lockPath, (old, old))
pa.externalChanges.checkSyncLock()
st, out = admin.json('GET', '/api/folders')
ck.check('an expired lock opens the site again',
         st == 200, (st, out))
st, out = anon.json('GET', '/api/share/%s' % lockToken)
ck.check('share content is open after the lock is gone',
         st == 200, (st, out))
st, out = anon.json('GET', '/api/task')
ck.check('the task window is clear after the lock is gone',
         st == 200 and out.get('maintenance') is False, (st, out))
os.remove(lockPath)
admin.json('POST', '/api/share/close', {'path': pubPath})

# ===== 17.21: the actualization closes the site, but not the share links =====

ck.section('shares stay open while the storage is actualized (17.21)')
st, out = admin.json('POST', '/api/folder/share',
                     {'path': pubPath, 'subfolders': True})
actToken = out.get('shareToken')
realActualize = pa.albums.actualize
actState = {'sleep': True}


def slowActualize(progress=None, meta=True):
    if actState['sleep']:
        for i in range(60):
            time.sleep(0.1)
            if progress:
                progress.setMessage('Сканирование: %d' % i)
    return realActualize(progress=progress, meta=meta)


pa.albums.actualize = slowActualize
try:
    started = pa.status.startActualize()
    ck.check('the actualization task is running',
             bool(started) and
             (pa.status.maintenanceTask() or {}).get('name') == 'actualize',
             started)
    st, out = admin.json('GET', '/api/folders')
    ck.check('the private routes are closed during the actualization',
             st == 503 and out.get('errCode') == 'maintenance', (st, out))
    st, out = anon.json('GET', '/api/share/%s' % actToken)
    ck.check('a share link answers during the actualization (17.21)',
             st == 200 and out.get('status') == 'ok' and
             out.get('folder', {}).get('name'), (st, out))
    st, hdrs, data = anon.req('GET', '/s/%s' % actToken)
    ck.check('the public share page opens during the actualization',
             st == 200, st)
    # the scan no longer holds the collection lock: a reader does not
    # wait for the end of the actualization
    began = time.time()
    folder = pa.albums.albumByPath(pubPath)
    ck.check('the albums are readable while the actualization runs (17.21)',
             folder is not None and (time.time() - began) < 0.5,
             round(time.time() - began, 3))
finally:
    actState['sleep'] = False
    pa.albums.actualize = realActualize
    for i in range(100):
        if pa.status.maintenanceTask() is None:
            break
        time.sleep(0.2)
    admin.json('POST', '/api/share/close', {'path': pubPath})

# ===== 21: speed of the phone page: thumbnails, portions, setup =====

ck.section('speed: thumbnails and previews over HTTP (21.2)')
blobs = pa.albums.blobs


def heavyJpeg(base):
    # a valid JPEG with big COM segments: a heavy original of a small
    # picture (the thumbnail must be much lighter than the original)
    extra = b''
    for i in range(4):
        payload = b'x' * 60000
        extra += (b'\xff\xfe' + (len(payload) + 2).to_bytes(2, 'big') +
                  payload)
    return base[:2] + extra + base[2:]


speedAlbum = pa.albums.createAlbum('', 'Скорость', createdBy=1)
speedPhoto = pa.albums.uploadPhoto(speedAlbum.path(), 'heavy.jpg',
                                   heavyJpeg(JPG), 'image/jpeg',
                                   createdBy=1)
speedPath = speedAlbum.path()
speedHash = speedPhoto.get('hash')
originalBytes = len(heavyJpeg(JPG))
st, hdrs, data = admin.req('GET', '/api/media/%s?size=thumb' % speedHash)
ck.check('?size=thumb answers a small JPEG, not the original photo',
         st == 200 and hdrs.get('content-type') == 'image/jpeg' and
         0 < len(data) < originalBytes // 4 and len(data) < 60000,
         (st, len(data), originalBytes))
ck.check('?size=thumb is cached as immutable media (21.2)',
         'max-age=31536000' in (hdrs.get('cache-control') or '') and
         'immutable' in (hdrs.get('cache-control') or ''),
         hdrs.get('cache-control'))
st, hdrs, prevData = admin.req('GET', '/api/media/%s?size=preview'
                               % speedHash)
ck.check('?size=preview answers the viewer image, also smaller than the '
         'original (21.2)',
         st == 200 and hdrs.get('content-type') == 'image/jpeg' and
         0 < len(prevData) < originalBytes and
         'immutable' in (hdrs.get('cache-control') or ''),
         (st, len(prevData), originalBytes))
st, hdrs, prioData = admin.req(
    'GET', '/api/media/%s?size=preview&priority=1' % speedHash)
ck.check('the viewer marks its requests with priority=1 (21.7)',
         st == 200 and hdrs.get('content-type') == 'image/jpeg' and
         prioData == prevData and
         'immutable' in (hdrs.get('cache-control') or ''),
         (st, len(prioData)))
st, hdrs, origData = admin.req('GET', '/api/media/%s' % speedHash)
ck.check('the original photo is still served without ?size (21.2)',
         st == 200 and len(origData) == originalBytes and
         origData != prevData, (st, len(origData), originalBytes))
# 21.2: no tool for thumbnails -> a placeholder, never the original
savedTool = blobs._imageTool
if os.path.isfile(blobs.thumbPath(speedHash)):
    os.remove(blobs.thumbPath(speedHash))
blobs._imageTool = ''
st, hdrs, phData = admin.req('GET', '/api/media/%s?size=thumb' % speedHash)
blobs._imageTool = savedTool
ck.check('a missing thumbnail answers a tiny placeholder, not the original',
         st == 200 and hdrs.get('content-type') == 'image/jpeg' and
         phData[:2] == b'\xff\xd8' and len(phData) < 2000 and
         'no-store' in (hdrs.get('cache-control') or ''),
         (st, len(phData), hdrs.get('cache-control')))
st, hdrs, data = admin.req('GET', '/api/media/%s?size=thumb' % speedHash)
ck.check('the next request makes the thumbnail itself (on demand)',
         st == 200 and data[:2] == b'\xff\xd8' and
         len(data) < originalBytes // 4 and
         'immutable' in (hdrs.get('cache-control') or ''), (st, len(data)))
for i in range(4):
    pa.albums.uploadPhoto(speedPath, 'more%d.png' % i, PNG + bytes([i]),
                          'image/png', createdBy=1)

ck.section('speed: portions of the folder rows (21.3)')
st, out = admin.json('GET', '/api/folder?path=%s&offset=0&limit=2'
                     % speedPath)
part1 = out.get('folder') or {}
st2, out2 = admin.json('GET', '/api/folder?path=%s&offset=2&limit=2'
                       % speedPath)
part2 = out2.get('folder') or {}
names1 = [r.get('name') for r in part1.get('photos') or []]
names2 = [r.get('name') for r in part2.get('photos') or []]
ck.check('the folder JSON comes in portions and carries the totals',
         st == 200 and len(names1) == 2 and len(names2) == 2 and
         not set(names1) & set(names2) and
         part1.get('photosTotal') == 5 and
         part1.get('mediaTotal') == 5 and
         part1.get('offset') == 0 and part1.get('limit') == 2,
         (names1, names2, part1.get('photosTotal')))
st, out = admin.json('GET', '/api/folder?path=%s' % speedPath)
whole = out.get('folder') or {}
ck.check('the default portion is 100 rows and there is no media duplicate',
         whole.get('limit') == 100 and 'media' not in whole and
         whole.get('photosTotal') == len(whole.get('photos') or []) == 5,
         (whole.get('limit'), sorted(whole.keys())[:8]))
firstRow = (whole.get('photos') or [{}])[0]
ck.check('a list row carries the tile fields only (21.3)',
         all(field not in firstRow for field in
             ('blob', 'mime', 'createdBy', 'added', 'updated')) and
         'preview' in firstRow and 'thumb' in firstRow and
         'url' in firstRow, sorted(firstRow.keys()))
ck.check('the folder JSON carries its archives (no second request, 21.3)',
         isinstance(whole.get('archives'), list))
st, out = admin.json('GET', '/api/folder?path=%s&limit=0' % speedPath)
full = out.get('folder') or {}
ck.check('limit=0 returns every row (the edit page asks for it)',
         len(full.get('photos') or []) == 5, len(full.get('photos') or []))
st, out = admin.json('POST', '/api/folder/share',
                     {'path': speedPath, 'subfolders': True})
speedToken = out.get('shareToken')
st, out = anon.json('GET', '/api/share/%s?offset=0&limit=1' % speedToken)
sharePart = out.get('folder') or {}
ck.check('the public share JSON is portioned too (21.3)',
         st == 200 and len(sharePart.get('photos') or []) == 1 and
         sharePart.get('photosTotal') == 5 and 'media' not in sharePart,
         sharePart.get('photosTotal'))
st, out = anon.json('GET', '/api/share/%s' % speedToken)
shareWhole = out.get('folder') or {}
ck.check('share rows carry the preview url (21.2)',
         st == 200 and '/api/share/%s/' % speedToken in
         ((shareWhole.get('photos') or [{}])[0].get('preview') or ''),
         (shareWhole.get('photos') or [{}])[0].get('preview'))
admin.json('POST', '/api/share/close', {'path': speedPath})
speedAlbum.delete()

ck.section('speed: setup and static assets (21.5)')
st, out = admin.json('GET', '/api/setup')
setupVersion = out.get('version')
ck.check('/api/setup gives the templates version and the user (21.5)',
         st == 200 and bool(setupVersion) and
         (out.get('userInfo') or {}).get('login') == 'admin' and
         bool(out.get('templates')), sorted(out.keys()))
st, out = admin.json('GET', '/api/setup?v=%s' % setupVersion)
ck.check('a client that knows the version gets no templates',
         st == 200 and 'templates' not in out and
         out.get('version') == setupVersion and
         bool(out.get('config')), sorted(out.keys()))
st, out = anon.json('GET', '/api/setup?v=%s' % setupVersion)
ck.check('without a session setup has no userInfo',
         st == 200 and 'userInfo' not in out, sorted(out.keys()))
st, hdrs, data = admin.req('GET', '/js/ModFolder.js',
                           headers={'Accept-Encoding': 'gzip'})
ck.check('a static JS file is gzipped and revalidated (21.5)',
         st == 200 and hdrs.get('content-encoding') == 'gzip' and
         len(data) < 12000 and
         'no-cache' in (hdrs.get('cache-control') or ''),
         (st, len(data), hdrs.get('content-type')))
etag = hdrs.get('etag') or ''
st, hdrs2, data2 = admin.req('GET', '/js/ModFolder.js',
                             headers={'If-None-Match': etag})
ck.check('an unchanged static file answers 304 by its ETag',
         st == 304 and data2 == b'', (st, len(data2)))
st, hdrs3, htmlData = admin.req('GET', '/index.html',
                                headers={'Accept-Encoding': 'gzip'})
raw = htmlData
if hdrs3.get('content-encoding') == 'gzip':
    raw = gzip.decompress(htmlData)
html = raw.decode('utf-8')
pageVersion = ''
mVer = re.search(r'js/Ui\.js\?v=([0-9a-f]+)', html)
if mVer:
    pageVersion = mVer.group(1)
ck.check('index.html carries the version in its asset urls (21.5)',
         st == 200 and pageVersion == setupVersion and
         'css/ui.css?v=' in html, html[:200])
st, hdrs5, jsData = admin.req('GET', '/js/ModFolder.js?v=' + pageVersion)
ck.check('a versioned static file may be cached for a year (21.5)',
         st == 200 and 'max-age=31536000' in
         (hdrs5.get('cache-control') or '') and
         'immutable' in (hdrs5.get('cache-control') or ''),
         hdrs5.get('cache-control'))

ck.section('speed: long-poll of the task state (21.4)')
t0 = _time.time()
st, out = anon.json('GET', '/api/task?wait=1')
waitMs = (_time.time() - t0) * 1000
ck.check('/api/task?wait=1 answers by its wait time (about a second)',
         st == 200 and out.get('maintenance') is False and
         700 <= waitMs <= 2500, waitMs)
import threading as _threading


def wakeTaskFolder():
    _time.sleep(0.2)
    pa.status.setSyncLock(int(_time.time()) + 20, started=1, title='')


waker = _threading.Thread(target=wakeTaskFolder)
waker.start()
t0 = _time.time()
st, out = anon.json('GET', '/api/task?wait=5')
wokeMs = (_time.time() - t0) * 1000
waker.join()
pa.status.clearSyncLock()
ck.check('a change on the server wakes the long-poll at once (21.4)',
         st == 200 and out.get('maintenance') is True and wokeMs < 2000,
         wokeMs)

# ===== 11.3.2/17.10.1: the pencil and the bin of the viewer, the
# warning file of the status page =====

ck.section('11.3.2/17.10.1: the rights of the viewer and the warning file')
rightsAlbum = pa.albums.createAlbum('', 'Права просмотра', createdBy=1)
rightsPhoto = pa.albums.uploadPhoto(rightsAlbum.path(), 'mine.png',
                                    photoBytes('rights'), 'image/png',
                                    createdBy=1)
rightsPath = rightsAlbum.path()
st, admFolder = getFolder(admin, rightsPath)
admRow = (admFolder.get('photos') or [{}])[0]
ck.check('the folder rows say what the user may do with a photo (11.3.2)',
         st == 200 and admRow.get('canDelete') is True and
         admRow.get('canEdit') is True, admRow.get('canDelete'))
st, aliceFolder = getFolder(alice, rightsPath)
aliceRow = (aliceFolder.get('photos') or [{}])[0]
ck.check('a stranger gets neither the pencil nor the bin of the viewer',
         st == 200 and aliceRow.get('canDelete') is False and
         aliceRow.get('canEdit') is False,
         (aliceRow.get('canDelete'), aliceRow.get('canEdit')))
warnFile = os.path.join(pa.albums.dirPath(), rightsPath, 'notes.txt')
with open(warnFile, 'w', encoding='utf-8') as f:
    f.write('not a photo')
pa.albums.actualize()
st, out = admin.json('GET', '/api/status')
rows = (out.get('summary') or {}).get('warnings') or []
warnRows = [w for w in rows if w.get('path') == warnFile]
ck.check('the status page shows the path of the bad file (17.10)',
         st == 200 and len(warnRows) == 1, warnRows)
st, out = alice.json('POST', '/api/status/warning/delete',
                     {'path': warnFile})
ck.check('a non-admin cannot delete a warning file (17.10.1)',
         st == 403 and out.get('errCode') == 'accessDenied' and
         os.path.isfile(warnFile), (st, out))
st, out = admin.json('POST', '/api/status/warning/delete',
                     {'path': warnFile})
ck.check('the admin deletes the file of a warning by its red cross '
         '(17.10.1)',
         st == 200 and out.get('path') == warnFile and
         out.get('removed') == 1 and not os.path.exists(warnFile) and
         'notes.txt' in (out.get('text') or ''), (st, out))
st, out = admin.json('GET', '/api/status')
rows = (out.get('summary') or {}).get('warnings') or []
ck.check('the warning is gone from the status page after the deletion',
         st == 200 and not [w for w in rows if w.get('path') == warnFile],
         rows)
st, out = admin.json('POST', '/api/status/warning/delete',
                     {'path': '/etc/hosts'})
ck.check('a warning file outside the storage is refused (17.10.1)',
         out.get('status') == 'error' and 'вне хранилища' in
         (out.get('reason') or '') and os.path.isfile('/etc/hosts'),
         (st, out))
rightsAlbum.delete()

# ===== 13.4.4: a file the storage already has is not sent again =====

ck.section('13.4.4: a file with a known hash is only linked')
st, out = admin.json('POST', '/api/folder', {'name': 'Хэши'})
hashPath = out.get('path')
body = photoBytes('hashfile')
fileHash = sha(body)
st, out = upload(admin, hashPath, 'first.png', body)
ck.check('the first upload stores the file',
         st == 200 and out.get('hash') == fileHash and
         not out.get('duplicate'), (st, out))
st, out = admin.json('GET', '/api/status')
looseBefore = (out.get('summary') or {}).get('blobs', {})
st, out = admin.json('POST', '/api/upload/check',
                     {'name': 'first.png', 'size': len(body),
                      'parentPath': hashPath, 'folder': hashPath,
                      'hash': fileHash})
ck.check('the check tells that the storage already has this very file',
         st == 200 and out.get('ok') is True and
         out.get('duplicate') is True and out.get('hash') == fileHash and
         out.get('kind') == 'photo', (st, out))
st, out = admin.json('POST', '/api/upload/check',
                     {'name': 'fresh.png', 'size': len(body),
                      'parentPath': hashPath, 'hash': '0' * 64})
ck.check('an unknown hash is not a duplicate',
         st == 200 and out.get('ok') is True and
         not out.get('duplicate'), (st, out))
# the same file into the same folder: no second link (17.18)
st, out = admin.json('POST', '/api/folder/photo/link',
                     {'path': hashPath, 'name': 'second.png',
                      'hash': fileHash})
ck.check('a link to the known file makes no second link in the folder',
         st == 200 and out.get('duplicate') is True and
         out.get('link') == 'first.png' and out.get('hash') == fileHash and
         names((getFolder(admin, hashPath)[1]).get('photos')) ==
         ['first.png'], (st, out))
# the same file into another folder: only a link, the blob is not stored
# twice and the body is not sent at all
st, out = admin.json('POST', '/api/folder', {'name': 'Хэши-2'})
hashPath2 = out.get('path')
st, out = admin.json('POST', '/api/folder/photo/link',
                     {'path': hashPath2, 'name': 'via_link.png',
                      'hash': fileHash})
ck.check('the link of a known file is made without the file body',
         st == 200 and out.get('hash') == fileHash and
         out.get('duplicate') is True and out.get('kind') == 'photo' and
         out.get('path') == hashPath2 and
         names((getFolder(admin, hashPath2)[1]).get('photos')) ==
         ['via_link.png'], (st, out))
st, out = admin.json('GET', '/api/status')
looseAfter = (out.get('summary') or {}).get('blobs', {})
ck.check('the linked file takes no new place in the blob storage',
         looseAfter.get('photo') == looseBefore.get('photo') and
         looseAfter.get('video') == looseBefore.get('video'),
         (looseBefore, looseAfter))
# the folder of the upload is made the same way (name or date)
st, out = admin.json('POST', '/api/folder/photo/link',
                     {'createDateAlbum': True, 'parentPath': hashPath,
                      'name': 'dated.png', 'hash': fileHash,
                      'albumName': 'Хэш-папка'})
ck.check('a link into a new folder names the folder like an upload',
         st == 200 and out.get('duplicate') is True and
         (out.get('folder') or {}).get('name') == 'Хэш-папка' and
         out.get('path', '').startswith(hashPath + '/') and
         out.get('kind') == 'photo', (st, out))
st, out = admin.json('POST', '/api/folder/photo/link',
                     {'path': hashPath, 'name': 'bad.png',
                      'hash': 'f' * 64})
ck.check('a link to a file the storage has not is notFound',
         st == 404, (st, out))
st, out = admin.json('POST', '/api/folder/photo/link',
                     {'path': hashPath, 'name': 'none.png'})
ck.check('a link without a hash is refused',
         out.get('status') == 'error' and 'hash' in (out.get('reason') or ''),
         (st, out))
st, out = admin.json('GET', urlFolder(hashPath))
rows = (out.get('folder') or {}).get('photos') or []
ck.check('a row of a photo tells who added the file (11.2)',
         st == 200 and rows and rows[0].get('createdByLogin') == 'admin',
         rows[:1])
# another file with a name that is already taken in the folder gets its
# own link name
st, out = admin.json('POST', '/api/folder', {'name': 'Хэши-3'})
hashPath3 = out.get('path')
otherBody = photoBytes('hashfileother')
st, out = upload(admin, hashPath3, 'other.png', otherBody)
otherHash = out.get('hash')
st, out = admin.json('POST', '/api/folder/photo/link',
                     {'path': hashPath, 'name': 'first.png',
                      'hash': otherHash})
ck.check('a link with a taken name gets a link name of its own',
         st == 200 and out.get('link') and
         out.get('link') != 'first.png' and
         out.get('hash') == otherHash and
         sorted(names((getFolder(admin, hashPath)[1]).get('photos'))) ==
         sorted(['first.png', out.get('link')]), (st, out))

# ===== 13.4.6: the folder of the upload is made once, the files go into it

ck.section('13.4.6: the folder of the upload is made once')
st, out = admin.json('POST', '/api/folder', {'name': 'Загрузка'})
loadPath = out.get('path')
st, out = admin.json('POST', '/api/folder',
                     {'parentPath': loadPath, 'dateTitle': True})
dateOnly = out.get('path')
ck.check('POST /api/folder with dateTitle makes the folder of the date',
         st == 200 and dateOnly and
         dateOnly.startswith(loadPath + '/') and
         re.match(r'^\d\d\.\d\d\.\d{4} \d\d:\d\d',
                  (out.get('folder') or {}).get('name', '')), (st, out))
st, out = admin.json('POST', '/api/folder',
                     {'parentPath': loadPath, 'dateTitle': True})
ck.check('a second date folder of the same minute gets its own title',
         st == 200 and out.get('path') != dateOnly and
         (out.get('folder') or {}).get('name', '').endswith('(2)'),
         (out.get('path'), (out.get('folder') or {}).get('name')))
for i in range(3):
    st, out = upload(admin, dateOnly, 'load%d.png' % i, photoBytes('load%d' % i))
ck.check('three files go into the folder that was made once',
         st == 200 and
         names((getFolder(admin, dateOnly)[1]).get('photos')) ==
         ['load0.png', 'load1.png', 'load2.png'],
         names((getFolder(admin, dateOnly)[1]).get('photos')))
st, out = admin.json('POST', '/api/folder/update',
                     {'path': dateOnly, 'name': 'Поездка'})
renamed = out.get('path')
for i in (3, 4):
    st, out = upload(admin, renamed, 'load%d.png' % i, photoBytes('load%d' % i))
folderRows = (getFolder(admin, loadPath)[1]).get('folders') or []
ck.check('the folder is renamed and the next files land in it, not in a '
         'new folder (13.4.6)',
         renamed and renamed != dateOnly and
         sorted(names((getFolder(admin, renamed)[1]).get('photos'))) ==
         sorted(['load0.png', 'load1.png', 'load2.png', 'load3.png',
                 'load4.png']) and
         len([f for f in folderRows
              if (f.get('name') or '') == 'Поездка']) == 1 and
         not [f for f in folderRows
              if re.match(r'^\d\d\.\d\.\d{4}', f.get('name') or '')],
         (renamed, [f.get('name') for f in folderRows]))

# ===== 11.13/11.12: the direct address of a blob and the address of the
# page with the photo =====

ck.section('11.13: the direct address of a blob (/photos/<hash>.<ext>)')
st, out = admin.json('POST', '/api/folder', {'name': 'Адреса'})
addrPath = out.get('path')
photoBody = photoBytes('addressfile')
st, out = upload(admin, addrPath, 'address.png', photoBody)
addrHash = out.get('hash')
blobUrl = (out.get('media') or {}).get('blobUrl') or ''
ck.check('a row of a photo carries its direct address (11.13)',
         st == 200 and blobUrl.startswith('/photos/') and
         blobUrl.endswith('.png') and
         addrHash in blobUrl, blobUrl)
# the address opens the file without any session (it is what a copied
# link is for) and answers with the type of the file
anonAddr = Client(PORT)
st, out = anonAddr.json('GET', '/api/setup')
st, hdrs, data = anonAddr.req('GET', blobUrl, csrf=False)
ck.check('the direct address gives the file without a session',
         st == 200 and data == photoBody and
         (hdrs.get('content-type') or '').startswith('image/png'),
         (st, hdrs.get('content-type'), len(data)))
ck.check('the direct address is cached forever (it is the content hash)',
         'immutable' in (hdrs.get('cache-control') or '') and
         'public' in (hdrs.get('cache-control') or ''),
         hdrs.get('cache-control'))
st, hdrs, data = anonAddr.req('GET', '/photos/' + addrHash, csrf=False)
ck.check('the address works without the extension too',
         st == 200 and data == photoBody, (st, len(data)))
st, hdrs, data = anonAddr.req('GET', '/photos/' + ('0' * 64) + '.jpg',
                              csrf=False)
ck.check('an address of a blob the storage has not is 404', st == 404,
         (st, data[:120]))
# a video goes through the same address
st, out = admin.json('POST', '/api/folder', {'name': 'Адреса видео'})
addrVideoPath = out.get('path')
st, out = admin.json(
    'POST', '/api/folder/photo?path=%s&name=clip.mp4' % quote(addrVideoPath),
    CLIP, headers={'Content-Type': 'video/mp4'})
videoBlobUrl = (out.get('media') or {}).get('blobUrl') or ''
st, hdrs, data = anonAddr.req('GET', videoBlobUrl, csrf=False)
ck.check('the direct address of a video gives the mp4 without a session',
         st == 200 and videoBlobUrl.endswith('.mp4') and
         (hdrs.get('content-type') or '').startswith('video/mp4') and
         len(data) > 1000, (st, hdrs.get('content-type'), len(data)))
# the page with the photo: the address a copied link opens
st, out = admin.json('GET', '/api/folder?path=%s' % quote(addrPath))
rows = (out.get('folder') or {}).get('photos') or []
ck.check('the row of a photo keeps the address of the page (11.12)',
         st == 200 and rows and rows[0].get('hash') == addrHash and
         'blobUrl' in rows[0], rows[:1])
# 11.13/12.8: the video row of a folder and of «Статус» knows its
# container, codec, frame size and the direct address of the file
st, out = admin.json('GET', '/api/folder?path=%s' % quote(addrVideoPath))
vrows = (out.get('folder') or {}).get('videos') or []
ck.check('the row of a video names its container and its codec (12.8)',
         st == 200 and vrows and vrows[0].get('container') == 'mp4' and
         vrows[0].get('codec') == 'h264' and vrows[0].get('width') == 320 and
         vrows[0].get('height') == 240 and
         vrows[0].get('blobUrl') == videoBlobUrl, vrows[:1])
st, out = admin.json('GET', '/api/status')
topRows = [row for row in (out.get('videosTop') or [])
           if row.get('hash') == (vrows[0].get('hash') if vrows else '')]
ck.check('a video of the Status page keeps the direct address (11.13)',
         st == 200 and topRows and
         topRows[0].get('blobUrl') == videoBlobUrl and
         topRows[0].get('container') == 'mp4' and
         topRows[0].get('codec') == 'h264' and
         topRows[0].get('width') == 320 and topRows[0].get('height') == 240,
         topRows[:1])
st, hdrs, data = anonAddr.req('GET', videoBlobUrl, csrf=False)
ck.check('the address of a video of the Status page opens the file',
         st == 200 and len(data) == len(CLIP) and
         (hdrs.get('content-type') or '').startswith('video/mp4'),
         (st, hdrs.get('content-type'), len(data)))

# ===== 12.10: the conversion of the videos (todo6) =====

ck.section('12.10: the video conversion')
convertApi = pa.albums.videoConvert()
ffmpegReal = pa.albums.blobs.ffmpeg


def aviBytes(tag=b'MJPG'):
    """A small RIFF AVI (MJPEG + PCM), assembled here (todo6 4)."""
    def chunk(kind, body):
        pad = b'\x00' if len(body) % 2 else b''
        return kind + struct.pack('<I', len(body)) + body + pad
    avih = struct.pack('<IIIIIIIIII', 40000, 0, 0, 0, 40, 0, 2, 0,
                       640, 480)
    strh = bytearray(40)
    strh[0:4] = b'vids'
    # the tag names the codec: the tests make files of their own content
    strh[4:8] = tag
    struct.pack_into('<I', strh, 20, 1)
    struct.pack_into('<I', strh, 24, 25)
    struct.pack_into('<I', strh, 32, 40)
    strf = bytearray(20)
    struct.pack_into('<i', strf, 4, 640)
    struct.pack_into('<i', strf, 8, 480)
    strf[16:20] = tag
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
    hdrl = chunk(b'LIST', b'hdrl' + chunk(b'avih', avih) +
                 chunk(b'strh', bytes(strh)) +
                 chunk(b'strf', bytes(strf)) +
                 chunk(b'strh', bytes(strhA)) +
                 chunk(b'strf', bytes(strfA)))
    body = b'AVI ' + hdrl
    return b'RIFF' + struct.pack('<I', len(body)) + body


# the fake ffmpeg of the tests: a ready mp4 with a free box per source
binDir = os.path.join(WORK, 'binconv')
os.makedirs(binDir, exist_ok=True)
clipPath = os.path.join(WORK, 'clip-source.mp4')
write_bytes(clipPath, CLIP)
stubSource = (
    "#!@PY@\n"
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
    "print('progress=end')\n")
stubConv = os.path.join(binDir, 'ffmpeg')
write_bytes(stubConv, stubSource.replace('@PY@', sys.executable).replace(
    '@CLIP@', clipPath).encode('utf-8'))
os.chmod(stubConv, 0o755)
slowConv = os.path.join(binDir, 'ffmpeg-slow')
write_bytes(slowConv, (
    "#!/bin/sh\n"
    "i=0\n"
    "while [ $i -lt 200 ]; do\n"
    "  echo \"out_time_us=500000\"\n"
    "  echo \"speed=1.0x\"\n"
    "  sleep 0.2\n"
    "  i=$((i + 1))\n"
    "done\n").encode('ascii'))
os.chmod(slowConv, 0o755)
pa.albums.blobs.probeChecked = True
pa.albums.blobs.ffmpeg = stubConv
pa.albums.blobs.ffprobe = None

st, out = admin.json('GET', '/api/status')
vblock = out.get('videoConvert') or {}
ck.check('12.10: the status page gets the block «Конвертация видео»',
         st == 200 and vblock.get('available') is True and
         vblock.get('enabled') is True and
         vblock.get('serverRole') is True and
         vblock.get('auto') is True and
         vblock.get('running') is False and
         isinstance(vblock.get('totals'), dict) and
         isinstance(vblock.get('log'), list) and
         vblock.get('settings', {}).get('codec') == 'h264',
         vblock)
st, out = admin.json('POST', '/api/folder', {'name': 'Конвертация видео'})
convPath = out.get('path')
st, out = upload(admin, convPath, 'old.avi', aviBytes(), 'video/x-msvideo')
aviHash = out.get('hash')
aviMedia = out.get('photo') or {}
ck.check('12.10: an AVI is loaded and its row names avi/mjpeg',
         st == 200 and out.get('kind') == 'video' and
         aviMedia.get('container') == 'avi' and
         aviMedia.get('codec') == 'mjpeg' and aviHash, aviMedia)
# 2.8: the upload of a video a browser cannot play starts the task by
# itself
waited = None
for _ in range(100):
    time.sleep(0.2)
    st, out = admin.json('GET', '/api/status')
    vblock = out.get('videoConvert') or {}
    if vblock.get('state') == 'done' and not vblock.get('running'):
        waited = vblock
        break
ck.check('12.10: the upload of an AVI starts the conversion by itself '
         '(2.8)',
         bool(waited) and waited.get('totals', {}).get('done') == 1 and
         waited.get('totals', {}).get('errors') == 0,
         waited)
st, out = admin.json('GET', '/api/folder?path=%s' % quote(convPath))
vrows = (out.get('folder') or {}).get('videos') or []
ck.check('12.10: after the conversion the viewer plays mp4/h264 (2.5)',
         vrows and vrows[0].get('container') == 'mp4' and
         vrows[0].get('codec') == 'h264' and
         vrows[0].get('blobUrl', '').endswith('.mp4') and
         vrows[0].get('name') == 'old.avi' and
         vrows[0].get('hash') != aviHash, vrows[:1])
convNew = vrows[0].get('hash') if vrows else ''
st, hdrs, data = anonAddr.req('GET', '/photos/%s.mp4' % convNew, csrf=False)
ck.check('12.10: the direct address of the converted video works',
         st == 200 and len(data) == len(CLIP) + 8 + 68 and
         (hdrs.get('content-type') or '').startswith('video/mp4'),
         (st, len(data)))
st, out = admin.json('GET', '/api/videoconvert/state?hash=%s' % aviHash,
                     csrf=False)
ck.check('12.10: the viewer asks about the conversion of its video (2.9)',
         st == 200 and out.get('state') == 'done' and
         'онвертировано' in (out.get('text') or '') and
         out.get('percent') == 99, out)

# the buttons of the status page: stop and start (2.10)
pa.albums.blobs.ffmpeg = slowConv
st, out = upload(admin, convPath, 'slow.avi', aviBytes(b'FMP4'),
                 'video/x-msvideo')
slowHash = out.get('hash')
running = None
for _ in range(100):
    time.sleep(0.2)
    st, out = admin.json('GET', '/api/status')
    vblock = out.get('videoConvert') or {}
    if vblock.get('running') and isinstance(vblock.get('current'), dict):
        running = vblock
        break
    if vblock.get('running') and running is None:
        # the loop is on, the file has not started yet: keep waiting
        running = vblock
ck.check('12.10: the running task shows the current file and the bars '
         '(2.7)',
         bool(running) and running.get('state') == 'running' and
         isinstance(running.get('current'), dict) and
         running.get('current', {}).get('name') in ('slow.avi', 'old.avi') and
         running.get('totals', {}).get('files', 0) >= 1 and
         isinstance(running.get('percent'), int), running)
st, out = admin.json('GET', '/api/videoconvert/state?hash=%s' % slowHash,
                     csrf=False)
ck.check('12.10: the viewer is told that the conversion is on its way '
         '(2.9)',
         st == 200 and out.get('state') in ('running', 'waiting') and
         'онвертация' in (out.get('text') or ''), out)
st, out = admin.json('POST', '/api/status/videoconvert', {'action': 'stop'})
ck.check('12.10: the ✕ button stops the task (2.10)',
         st == 200, (st, out))
stopped = None
for _ in range(150):
    time.sleep(0.2)
    st, out = admin.json('GET', '/api/status')
    vblock = out.get('videoConvert') or {}
    task = out.get('task') or {}
    if not vblock.get('running') and not out.get('busy'):
        stopped = vblock
        break
ck.check('12.10: the stopped task keeps the original and says it was '
         'stopped',
         bool(stopped) and stopped.get('state') == 'stopped' and
         not stopped.get('current'), stopped)
st, out = admin.json('GET', '/api/folder?path=%s' % quote(convPath))
srows = [r for r in ((out.get('folder') or {}).get('videos') or [])
         if r.get('name') == 'slow.avi']
ck.check('12.10: the stopped file is still the old AVI in the folder',
         srows and srows[0].get('container') == 'avi' and
         srows[0].get('hash') == slowHash, srows[:1])
pa.albums.blobs.ffmpeg = stubConv
st, out = admin.json('POST', '/api/status/videoconvert', {'action': 'start'})
ck.check('12.10: the ▶ button starts the task again (2.10)',
         st == 200, (st, out))
restarted = None
for _ in range(150):
    time.sleep(0.2)
    st, out = admin.json('GET', '/api/status')
    vblock = out.get('videoConvert') or {}
    if vblock.get('state') == 'done' and not vblock.get('running'):
        restarted = vblock
        break
ck.check('12.10: the repeated run converts what the stopped one left',
         bool(restarted) and restarted.get('totals', {}).get('done') == 1 and
         restarted.get('totals', {}).get('errors') == 0, restarted)
st, out = admin.json('GET', '/api/folder?path=%s' % quote(convPath))
srows = [r for r in ((out.get('folder') or {}).get('videos') or [])
         if r.get('name') == 'slow.avi']
ck.check('12.10: the AVI of the stopped run is mp4/h264 now',
         srows and srows[0].get('container') == 'mp4' and
         srows[0].get('codec') == 'h264', srows[:1])
# 2.11: the client role has no conversion at all
origRole = convertApi.isServerRole
convertApi.isServerRole = lambda: False
try:
    st, out = admin.json('GET', '/api/status')
    clientBlock = out.get('videoConvert') or {}
    stStart, outStart = admin.json('POST', '/api/status/videoconvert',
                                   {'action': 'start'})
finally:
    convertApi.isServerRole = origRole
ck.check('12.10: the client role has no conversion and no buttons (2.11)',
         clientBlock.get('serverRole') is False and
         clientBlock.get('available') is False and
         stStart >= 400, (clientBlock, stStart, outStart))
pa.albums.blobs.ffmpeg = None
st, out = admin.json('POST', '/api/status/videoconvert', {'action': 'start'})
ck.check('12.10: the start of the conversion needs ffmpeg (раздел 7)',
         st >= 400, (st, out))
pa.albums.blobs.ffmpeg = ffmpegReal
st, out = admin.json('GET', '/api/status')
ck.check('12.10: the status block is back with the real tools',
         st == 200 and 'videoConvert' in out and
         isinstance(out.get('videoConvert', {}).get('log'), list))

# ===== 12.11: the Open Graph pages for the messengers =====

ck.section('12.11: link previews for Telegram, Viber and the others')
st, out = admin.json('POST', '/api/folder', {'name': 'Превью'})
prevPath = out.get('path')
st, out = upload(admin, prevPath, 'preview-photo.png', PNG, 'image/png')
photoHash2 = out.get('hash')
st, out = upload(admin, prevPath, 'preview-clip.mp4', CLIP, 'video/mp4')
videoHash2 = out.get('hash')


def botReq(path, agent, accept=''):
    headers = {'User-Agent': agent}
    if accept:
        headers['Accept'] = accept
    return anonAddr.req('GET', path, headers=headers, csrf=False)


st, hdrs, data = botReq('/photos/%s.png' % photoHash2, 'TelegramBot (like TwitterBot)')
page = data.decode('utf-8', 'replace')
ck.check('12.11: a photo link gives Telegram a page with the Open Graph '
         'tags (12.11)',
         st == 200 and (hdrs.get('content-type') or '').startswith('text/html')
         and 'property="og:image"' in page and
         ('/photos/%s.png?size=preview' % photoHash2) in page and
         'property="og:title"' in page and
         'property="og:type" content="website"' in page and
         'name="twitter:card"' in page and
         'property="og:image:width"' in page, page[:300])
st, hdrs, data = botReq('/photos/%s.png' % photoHash2, 'TelegramBot',
                        'image/avif,image/webp,*/*')
ck.check('12.11: the image of the preview and an <img> get the file itself',
         st == 200 and (hdrs.get('content-type') or '').startswith('image/png')
         and data == PNG, (st, hdrs.get('content-type'), len(data)))
st, hdrs, data = botReq('/photos/%s.png?raw=1' % photoHash2, 'TelegramBot')
ck.check('12.11: ?raw=1 always gives the file',
         st == 200 and data == PNG, (st, len(data)))
st, hdrs, data = botReq('/photos/%s.png?size=preview' % photoHash2,
                        'TelegramBot')
ck.check('11.18: the og:image of a photo page is the small preview, not the '
         'original file (Telegram does not take files over 5 MB)',
         st == 200 and (hdrs.get('content-type') or '') == 'image/jpeg' and
         len(data) > 0 and data != PNG, (st, hdrs.get('content-type'),
                                         len(data)))
st, hdrs, data = anonAddr.req(
    'GET', '/photos/%s.png' % photoHash2, csrf=False,
    headers={'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64)',
             'Accept': 'text/html,application/xhtml+xml'})
ck.check('11.18: a browser opening the /photos/ link gets the file itself, '
         'not the HTML page',
         st == 200 and (hdrs.get('content-type') or '').startswith('image/png')
         and data == PNG, (st, hdrs.get('content-type'), len(data)))
st, hdrs, data = anonAddr.req(
    'GET', '/photos/%s.mp4' % videoHash2, csrf=False,
    headers={'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64)',
             'Accept': 'text/html,application/xhtml+xml'})
ck.check('11.18: a browser opening a video link gets the video file',
         st == 200 and (hdrs.get('content-type') or '').startswith('video/'),
         (st, hdrs.get('content-type')))
st, hdrs, data = botReq('/photos/%s.mp4' % videoHash2, 'Viber')
vpage = data.decode('utf-8', 'replace')
ck.check('12.11: a video link gives a playable video preview (og:video)',
         st == 200 and 'property="og:video"' in vpage and
         ('/photos/%s.mp4?raw=1' % videoHash2) in vpage and
         'property="og:video:type" content="video/mp4"' in vpage and
         'property="og:video:width"' in vpage and
         'property="og:image" content="http://127.0.0.1:%d/posters/%s.jpg"' % (
             PORT, videoHash2) in vpage and
         'property="og:type" content="video.other"' in vpage, vpage[:400])
st, hdrs, data = botReq('/posters/%s.jpg' % videoHash2, 'TelegramBot')
ck.check('12.11: the poster of a video is open without a session (og:image)',
         st == 200 and (hdrs.get('content-type') or '') == 'image/jpeg' and
         len(data) > 100, (st, hdrs.get('content-type'), len(data)))
st, hdrs, data = botReq('/photos/%s.mp4?raw=1' % videoHash2, 'TelegramBot')
ck.check('12.11: the video of the preview gets the mp4 itself',
         st == 200 and (hdrs.get('content-type') or '').startswith('video/mp4'),
         (st, hdrs.get('content-type')))
st, hdrs, data = botReq('/photos/%s.png' % ('0' * 64), 'TelegramBot')
ck.check('12.11: a photo the storage has not is 404 to a crawler too',
         st == 404, (st, data[:120]))
# the public share link: the crawler gets the page, a browser the SPA
st, out = admin.json('POST', '/api/folder/share', {'path': prevPath,
                                                   'enable': True})
prevToken = out.get('shareToken') or ''
st, hdrs, data = botReq('/s/%s' % prevToken, 'Viber')
shpage = data.decode('utf-8', 'replace')
ck.check('12.11: a share link gives the messenger the folder preview',
         st == 200 and (hdrs.get('content-type') or '').startswith('text/html')
         and 'property="og:title" content="Превью"' in shpage and
         'property="og:image"' in shpage and
         '/api/share/%s/photo/' % prevToken in shpage and
         'Превью' in shpage, shpage[:400])
st, hdrs, data = botReq('/s/%s' % prevToken,
                        'Mozilla/5.0 (X11; Linux x86_64)')
ck.check('12.11: a browser still gets the share page of the site',
         st == 200 and b'Share.js' in data and
         b'og:title' not in data, (st, len(data)))
st, hdrs, data = botReq('/s/%s' % ('0' * 32), 'TelegramBot')
ck.check('12.11: a wrong share token is not previewed',
         st == 200 and b'Share.js' in data, (st, len(data)))
st, hdrs, data = botReq('/s/%s' % prevToken, 'TelegramBot')
coverUrl = ''
for part in data.decode('utf-8', 'replace').split('"'):
    if '/api/share/%s/' % prevToken in part:
        coverUrl = part
        break
coverPath = ''
if '://' in coverUrl:
    coverPath = '/' + coverUrl.split('://', 1)[1].split('/', 1)[1]
st2, hdrs2, data2 = botReq(coverPath, 'TelegramBot') if coverPath else (0, {}, b'')
ck.check('12.11: the cover of the shared folder is open without a session',
         bool(coverUrl) and st2 == 200 and
         (hdrs2.get('content-type') or '').startswith('image/') and
         len(data2) > 50, (coverUrl, st2, hdrs2.get('content-type'),
                           len(data2)))

# ===== 29.12: the old video that was converted does not come back =====

ck.section('29.12: a converted video is not stored twice')
ck.check('29.12: the converted blob keeps the hash of its source',
         (pa.albums.blobs.meta(convNew, kind='video') or {}).get(
             'convertedFrom') == aviHash,
         pa.albums.blobs.meta(convNew, kind='video'))
st, out = upload(admin, convPath, 'old-again.avi', aviBytes(),
                 'video/x-msvideo')
ck.check('29.12: the same old AVI uploaded again becomes a link to the '
         'converted MP4',
         st == 200 and out.get('hash') == convNew and
         (out.get('photo') or {}).get('container') == 'mp4' and
         (out.get('photo') or {}).get('hash') == convNew, out)
st, out = admin.json('GET', '/api/folder?path=%s' % quote(convPath))
vrows2 = (out.get('folder') or {}).get('videos') or []
ck.check('29.12: the folder has no second copy of the same video',
         len([r for r in vrows2 if r.get('hash') == convNew]) >= 1 and
         all(r.get('hash') != aviHash for r in vrows2) and
         not pa.albums.blobs.exists(aviHash, 'video'), vrows2)
st, out = admin.json('POST', '/api/folder/photo/link',
                     {'path': convPath, 'name': 'by-hash.avi',
                      'hash': aviHash})
ck.check('29.12: a link by the hash of the old file points at the MP4',
         st == 200 and out.get('hash') == convNew, (st, out))

# ===== 11.23: поворот фотографии =====

ck.section('11.23: the photo turns in the card')


def turnPng(width, height):
    # 11.23: a real picture of two colours: the top part is red and the
    # bottom part is blue, so the turn is visible in the pixels
    from PIL import Image
    import io
    img = Image.new('RGB', (width, height), (200, 20, 20))
    for x in range(width):
        for y in range(height // 2, height):
            img.putpixel((x, y), (20, 20, 200))
    buf = io.BytesIO()
    img.save(buf, 'JPEG', quality=95)
    return buf.getvalue()


st, out = admin.json('POST', '/api/folder', {'name': 'Поворот',
                                             'parentPath': ''})
turnPath = out.get('path')
turnBytes = turnPng(80, 40)
st, out = upload(admin, turnPath, 'side.jpg', turnBytes, 'image/jpeg')
turnHash = out.get('hash')
st, out = admin.json('POST', '/api/folder/photos/copy',
                     {'path': turnPath, 'targetPath': subPath,
                      'linkNames': ['side.jpg']})
ck.check('11.23: the photo is in two folders before the turn',
         st == 200 and out.get('copied') == 1, (st, out))
st, out = bob.json('POST', '/api/photo/rotate',
                   {'hash': turnHash, 'direction': 'cw'})
ck.check('11.23: a stranger cannot turn the photo of another user',
         st in (403, 404) and out.get('status') == 'error', (st, out))
st, out = admin.json('POST', '/api/photo/rotate',
                     {'hash': turnHash, 'direction': 'cw'})
turnedHash = out.get('hash')
ck.check('11.23: the turn gives the photo a new hash and sizes',
         st == 200 and turnedHash and turnedHash != turnHash and
         out.get('width') == 40 and out.get('height') == 80 and
         (out.get('preview') or '').endswith('?size=preview'), (st, out))
ck.check('11.23: the old blob and its metadata are gone',
         not pa.albums.blobs.exists(turnHash, 'photo') and
         pa.albums.blobs.exists(turnedHash, 'photo'),
         (turnHash, turnedHash))
st, out = admin.json('GET', '/api/folder?path=%s' % quote(turnPath))
turnRows = (out.get('folder') or {}).get('photos') or []
ck.check('11.23: the folder of the photo shows the turned blob',
         len(turnRows) == 1 and turnRows[0].get('hash') == turnedHash and
         turnRows[0].get('width') == 40 and
         turnRows[0].get('height') == 80, turnRows)
st, out = admin.json('GET', '/api/folder?path=%s' % quote(subPath))
subRows = [r for r in ((out.get('folder') or {}).get('photos') or [])
           if r.get('name') == 'side.jpg']
ck.check('11.23: every link of every folder moved to the new blob',
         st == 200 and len(subRows) == 1 and
         subRows[0].get('hash') == turnedHash and
         (subRows[0].get('blobUrl') or '') ==
         '/photos/%s.jpg' % turnedHash, subRows)
st, hdrs, data = admin.req('GET', '/api/media/%s?size=preview' %
                            turnedHash)
ck.check('11.23: the preview of the turned photo is a picture',
         st == 200 and (hdrs.get('content-type') or
                        hdrs.get('Content-Type') or '').startswith(
             'image/jpeg'), (st, hdrs.get('content-type')))
from PIL import Image as _TurnImage
import io as _turnIo
with open(pa.albums.blobs.blobPath('%s.jpg' % turnedHash,
                                  kind='photo'), 'rb') as _f:
    _turnedData = _f.read()
with _TurnImage.open(_turnIo.BytesIO(_turnedData)) as _turned:
    cwSize = _turned.size
    # clockwise: the red top of the picture is on its right side now
    cwLeft = _turned.getpixel((4, cwSize[1] // 2))
    cwRight = _turned.getpixel((cwSize[0] - 5, cwSize[1] // 2))
ck.check('11.23: the picture itself is turned clockwise',
         cwSize == (40, 80) and cwLeft[2] > cwLeft[0] and
         cwRight[0] > cwRight[2], (cwSize, cwLeft, cwRight))
st, out = admin.json('POST', '/api/photo/rotate',
                     {'hash': turnedHash, 'direction': 'ccw'})
backHash = out.get('hash')
ck.check('11.23: the turn back gives a new blob of the old look',
         st == 200 and backHash and backHash != turnedHash and
         out.get('width') == 80 and out.get('height') == 40, (st, out))
with open(pa.albums.blobs.blobPath('%s.jpg' % backHash,
                                  kind='photo'), 'rb') as _f:
    _backData = _f.read()
with _TurnImage.open(_turnIo.BytesIO(_backData)) as _back:
    backSize = _back.size
    backTop = _back.getpixel((backSize[0] // 2, 3))
    backBottom = _back.getpixel((backSize[0] // 2, backSize[1] - 4))
ck.check('11.23: the picture is upright again',
         backSize == (80, 40) and backTop[0] > backTop[2] and
         backBottom[2] > backBottom[0], (backSize, backTop, backBottom))
meta = pa.albums.blobs.meta(backHash, kind='photo')
ck.check('11.23: the metadata of the photo follows the new blob',
         meta.get('rotatedFrom') == turnedHash and
         meta.get('width') == 80 and meta.get('height') == 40 and
         not (meta.get('exif') or {}).get('orientation'), meta)
st, out = admin.json('POST', '/api/photo/rotate',
                     {'hash': backHash, 'direction': 'sideways'})
ck.check('11.23: an unknown direction is refused',
         out.get('status') == 'error' and
         'direction' in (out.get('reason') or ''), (st, out))
st, out = admin.json('POST', '/api/photo/rotate',
                     {'hash': 'f' * 64, 'direction': 'cw'})
ck.check('11.23: turning a missing photo is notFound', st == 404,
         (st, out))

# ===== 11.24: «Смотреть всё» по подпапкам =====

ck.section('11.24: the photos of all subfolders')
st, out = admin.json('POST', '/api/folder', {'name': 'Смотреть всё',
                                             'parentPath': ''})
allPath = out.get('path')
st, out = admin.json('POST', '/api/folder', {'name': 'Первая',
                                             'parentPath': allPath})
allChild1 = out.get('path')
st, out = admin.json('POST', '/api/folder', {'name': 'Вторая',
                                             'parentPath': allPath})
allChild2 = out.get('path')
st, out = admin.json('POST', '/api/folder', {'name': 'Глубокая',
                                             'parentPath': allChild2})
allDeep = out.get('path')
upload(admin, allPath, 'own.png', photoBytes('own'))
upload(admin, allChild1, 'a.png', photoBytes('all-a'))
upload(admin, allChild2, 'b.png', photoBytes('all-b'))
upload(admin, allDeep, 'c.png', photoBytes('all-c'))
upload(admin, allDeep, 'clip.mp4', CLIP, 'video/mp4')
st, out = admin.json('GET', '/api/folder?path=%s' % quote(allPath))
allFolder = out.get('folder') or {}
ck.check('11.24: the folder page knows how many photos the subfolders '
         'keep and their cover',
         st == 200 and allFolder.get('allPhotosCount') == 3 and
         (allFolder.get('allCover') or '').startswith('/api/media/'),
         (allFolder.get('allPhotosCount'), allFolder.get('allCover')))
st, out = admin.json('GET', '/api/folder?path=%s' % quote(allChild1))
ck.check('11.24: a folder without subfolders has no view-all tile',
         st == 200 and (out.get('folder') or {}).get('allPhotosCount') == 0
         and (out.get('folder') or {}).get('allCover') is None, out)
st, out = admin.json('GET', '/api/folder/all-photos?path=%s&offset=0'
                     '&limit=500' % quote(allPath))
rowsAll = out.get('photos') or []
ck.check('11.24: the mode gives the photos of the folder and all its '
         'subfolders',
         st == 200 and out.get('total') == 4 and
         [r.get('name') for r in rowsAll] ==
         ['own.png', 'b.png', 'c.png', 'a.png'],
         (out.get('total'), [r.get('name') for r in rowsAll]))
ck.check('11.24: the rows of the mode carry their folder and the data of '
         'the viewer',
         rowsAll and all(r.get('folderPath') and r.get('preview') and
                         r.get('thumb') for r in rowsAll) and
         rowsAll[2].get('folderPath') == allDeep and
         all(r.get('kind') == 'photo' for r in rowsAll),
         [r.get('folderPath') for r in rowsAll])
st, out = admin.json('GET', '/api/folder/all-photos?path=%s&offset=1'
                     '&limit=2' % quote(allPath))
ck.check('11.24: the mode comes in portions',
         st == 200 and out.get('total') == 4 and
         [r.get('name') for r in (out.get('photos') or [])] ==
         ['b.png', 'c.png'], out)
st, out = carol.json('GET', '/api/folder/all-photos?path=%s' %
                     quote(allPath))
ck.check('11.24: a stranger is not given the photos of a foreign folder',
         st == 404 or not (out.get('photos') or []), (st, out))

# 11.25: страница «Смотреть всё» — папки подряд, фото, потом видео
st, out = admin.json('GET', '/api/folder/all-media?path=%s&offset=0'
                     '&limit=100' % quote(allPath))
allGroups = out.get('groups') or []
ck.check('11.25: the page gives the folders of the subtree with photos '
         'and videos',
         st == 200 and out.get('total') == 5 and
         out.get('photosTotal') == 4 and out.get('videosTotal') == 1 and
         [g.get('path') for g in allGroups] ==
         [allPath, allChild2, allDeep, allChild1] and
         [r.get('name') for r in allGroups[0].get('photos') or []] ==
         ['own.png'] and
         [r.get('name') for r in allGroups[2].get('photos') or []] ==
         ['c.png'] and
         [r.get('name') for r in allGroups[2].get('videos') or []] ==
         ['clip.mp4'] and
         (allGroups[2].get('photos') or [{}])[0].get('folderPath') ==
         allDeep and
         out.get('folder', {}).get('path') == allPath, out.get('total'))
ck.check('11.25: every group of the page carries its path (crumbs) and '
         'the counts',
         all(g.get('breadcrumbs') and g.get('name') for g in allGroups) and
         [c.get('path') for c in allGroups[2].get('breadcrumbs')] ==
         [allPath, allChild2, allDeep] and
         allGroups[2].get('photosTotal') == 1 and
         allGroups[2].get('videosTotal') == 1 and
         allGroups[0].get('photosTotal') == 1, allGroups[2])
st, out = admin.json('GET', '/api/folder/all-media?path=%s&offset=2'
                     '&limit=2' % quote(allPath))
ck.check('11.25: the page comes in portions (the photo of a folder and '
         'its video in one group)',
         st == 200 and out.get('total') == 5 and
         [(g.get('path'), [r.get('name') for r in g.get('photos') or []],
           [r.get('name') for r in g.get('videos') or []])
          for g in out.get('groups') or []] ==
         [(allDeep, ['c.png'], ['clip.mp4'])], out)
st, out = admin.json('GET', '/api/folder/all-media?path=%s&offset=2'
                     '&limit=1' % quote(allPath))
ck.check('11.25: a portion that cuts a folder in the middle keeps the '
         'counts of the whole folder',
         st == 200 and
         [(g.get('path'), [r.get('name') for r in g.get('photos') or []],
           [r.get('name') for r in g.get('videos') or []],
           g.get('photosTotal'), g.get('videosTotal'))
          for g in out.get('groups') or []] ==
         [(allDeep, ['c.png'], [], 1, 1)], out)
st, out = admin.json('GET', '/api/folder/all-videos?path=%s&offset=0'
                     '&limit=0' % quote(allPath))
ck.check('11.25: the videos of the whole subtree for the video viewer',
         st == 200 and out.get('total') == 1 and
         (out.get('videos') or [{}])[0].get('name') == 'clip.mp4' and
         (out.get('videos') or [{}])[0].get('folderPath') == allDeep,
         out)
st, out = admin.json('GET', '/api/folder?path=%s' % quote(allPath))
allFolder2 = out.get('folder') or {}
ck.check('11.25: the tile counts photos and videos of the subfolders',
         allFolder2.get('allPhotosCount') == 3 and
         allFolder2.get('allVideosCount') == 1 and
         allFolder2.get('allMediaCount') == 4, allFolder2)
st, out = carol.json('GET', '/api/folder/all-media?path=%s' %
                     quote(allPath))
ck.check('11.25: a stranger is not given the page of a foreign folder',
         st == 404 and not (out.get('groups') or []), (st, out))
st, out = carol.json('GET', '/api/folder/all-videos?path=%s' %
                     quote(allPath))
ck.check('11.25: a stranger is not given the videos of a foreign folder',
         st == 404 and not (out.get('videos') or []), (st, out))

# 11.25: страница «Смотреть всё» по публичной ссылке
st, out = admin.json('POST', '/api/folder/share',
                     {'path': allPath, 'subfolders': True})
allToken = out.get('shareToken') or ''
st, out = anon.json('GET', '/api/share/%s' % allToken)
shareFolder = out.get('folder') or {}
ck.check('11.25: the share page knows the media of its subfolders',
         st == 200 and shareFolder.get('allPhotosCount') == 3 and
         shareFolder.get('allVideosCount') == 1 and
         shareFolder.get('allMediaCount') == 4 and
         (shareFolder.get('allCover') or '').startswith('/api/share/'),
         shareFolder.get('allMediaCount'))
st, out = anon.json('GET', '/api/share/%s/all?offset=0&limit=100' %
                    allToken)
shareGroups = out.get('groups') or []
ck.check('11.25: the share link gives the same groups of the subtree',
         st == 200 and out.get('total') == 5 and
         [g.get('path') for g in shareGroups] ==
         ['', 'vtoraya', 'vtoraya/glubokaya', 'pervaya'] and
         [r.get('name') for r in shareGroups[2].get('videos') or []] ==
         ['clip.mp4'] and
         all((r.get('url') or '').startswith('/api/share/%s/' % allToken)
             for r in (shareGroups[0].get('photos') or []) +
             (shareGroups[2].get('videos') or [])) and
         'createdByLogin' not in (shareGroups[0].get('photos') or [{}])[0],
         [g.get('path') for g in shareGroups])
ck.check('11.25: the paths of the share groups are inside the share',
         [c.get('path') for c in shareGroups[2].get('breadcrumbs')] ==
         ['', 'vtoraya', 'vtoraya/glubokaya'] and
         shareGroups[2].get('breadcrumbs', [{}])[0].get('name') ==
         'Смотреть всё', shareGroups[2].get('breadcrumbs'))
st, out = anon.json('GET', '/api/share/%s/all-photos?offset=0&limit=2' %
                    allToken)
ck.check('11.25: the share link gives the photos of the whole subtree',
         st == 200 and out.get('total') == 4 and
         [r.get('name') for r in out.get('photos') or []] ==
         ['own.png', 'b.png'], out)
st, out = anon.json('GET', '/api/share/%s/all-videos?offset=0&limit=0' %
                    allToken)
ck.check('11.25: the share link gives the videos of the whole subtree',
         st == 200 and out.get('total') == 1 and
         (out.get('videos') or [{}])[0].get('url', '')
         .startswith('/api/share/%s/' % allToken), out)
st, out = anon.json('GET', '/api/share/%s/all?path=pervaya' % allToken)
ck.check('11.25: the share page can be opened on a subfolder',
         st == 200 and [(g.get('path'), len(g.get('photos') or []))
                        for g in out.get('groups') or []] ==
         [('pervaya', 1)] and
         out.get('folder', {}).get('path') == 'pervaya', out)
# 20.3.7: the settings of an active share are not changed - the link is
# closed first and made again without the subfolders
st, out = admin.json('POST', '/api/share/close', {'path': allPath})
st, out = admin.json('POST', '/api/folder/share',
                     {'path': allPath, 'subfolders': False})
allToken2 = out.get('shareToken') or ''
ck.check('11.25: the share can be made without subfolders again',
         st == 200 and bool(allToken2) and allToken2 != allToken and
         out.get('shareSubfolders') is False, out)
st, out = anon.json('GET', '/api/share/%s/all?offset=0&limit=100' %
                    allToken2)
ck.check('11.25: a share without subfolders shows only the shared folder',
         st == 200 and [g.get('path') for g in out.get('groups') or []] ==
         [''] and
         [r.get('name') for r in
          (out.get('groups') or [{}])[0].get('photos') or []] ==
         ['own.png'] and out.get('total') == 1, out)
st, out = anon.json('GET', '/api/share/%s/all?path=pervaya' % allToken2)
ck.check('11.25: a share without subfolders does not show a subfolder',
         st == 404 and not (out.get('groups') or []), (st, out))

# ===== 17.22: чужую актуализацию не видно и не отменить =====

ck.section('17.22: the task of another user is nobody else business')
workActualize = pa.albums.actualize
actGate = {'sleep': True}


def gatedActualize(progress=None, meta=True):
    if actGate['sleep']:
        for i in range(80):
            time.sleep(0.1)
            if progress:
                progress.setMessage('Сканирование: %d' % i)
    return workActualize(progress=progress, meta=meta)


pa.albums.actualize = gatedActualize
try:
    started = pa.status.startActualize(user=pa.users.byName('admin'))
    ck.check('17.22: the actualization of the administrator is running',
             bool(started) and
             (pa.status.maintenanceTask() or {}).get('name') == 'actualize',
             started)
    st, out = admin.json('GET', '/api/task')
    ck.check('17.22: the initiator sees the task window with its phases',
             st == 200 and out.get('mine') is True and
             (out.get('task') or {}).get('title') == 'Актуализация' and
             isinstance((out.get('task') or {}).get('phases'), list),
             out)
    st, out = bob.json('GET', '/api/task')
    ck.check('17.22: another user is only told that the site is busy',
             st == 200 and out.get('maintenance') is True and
             out.get('mine') is False and out.get('canStop') is False and
             (out.get('task') or {}) == {'state': 'running'},
             out)
    st, out = anon.json('GET', '/api/task')
    ck.check('17.22: a stranger sees the same short answer',
             st == 200 and out.get('maintenance') is True and
             out.get('mine') is False and
             (out.get('task') or {}) == {'state': 'running'}, out)
    st, out = bob.json('POST', '/api/task/stop')
    ck.check('17.22: another user cannot stop the actualization',
             st in (403, 404) and out.get('status') == 'error' and
             out.get('errCode') == 'accessDenied' and
             (pa.status.maintenanceTask() or {}).get('name') == 'actualize'
             and not (pa.status.task or {}).get('cancelling'), (st, out))
    st, out = carol.json('POST', '/api/task/stop')
    ck.check('17.22: a plain user cannot stop it either',
             st in (403, 404) and out.get('errCode') == 'accessDenied' and
             (pa.status.maintenanceTask() or {}).get('name') == 'actualize',
             (st, out))
    st, out = bob.json('GET', '/api/status')
    ck.check('17.22: the status page is closed for another user',
             st == 503 and out.get('errCode') == 'maintenance', (st, out))
    st, out = bob.json('POST', '/api/status/actualize')
    ck.check('17.22: another user cannot start a task over it',
             st in (403, 503) and out.get('status') == 'error', (st, out))
finally:
    actGate['sleep'] = False
    pa.albums.actualize = workActualize
    for i in range(100):
        if pa.status.maintenanceTask() is None:
            break
        time.sleep(0.2)
st, out = admin.json('GET', '/api/task')
ck.check('17.22: the site opens after the actualization is over',
         st == 200 and out.get('maintenance') is False, (st, out))

# 17.23: запрос клиента, оставленный во время задачи, не теряется
reqPath = pa.externalChanges.requestPath()
pa.albums.actualize = gatedActualize
actGate['sleep'] = True
try:
    pa.status.startActualize(user=pa.users.byName('admin'))
    with open(reqPath, 'w', encoding='utf-8') as f:
        f.write(str(int(time.time())))
    ck.check('17.23: the request of the client waits for the running task',
             os.path.isfile(reqPath) and
             (pa.status.maintenanceTask() or {}).get('name') == 'actualize')
finally:
    actGate['sleep'] = False
# the task itself goes through the gate (8 s), then does the real
# actualization and only 2 s after its end the request is looked at:
# the wait has to cover all of it (the check used to cut it at 12 s)
applied = False
for i in range(200):
    time.sleep(0.2)
    if not os.path.isfile(reqPath):
        applied = True
        break
ck.check('17.23: the pending request is applied after the task itself',
         applied)
# the request starts its own actualization: let it end before anything
# else asks the server (a running task answers 503)
time.sleep(0.5)
for i in range(200):
    if pa.status.maintenanceTask() is None:
        break
    time.sleep(0.2)
pa.albums.actualize = workActualize
ck.check('17.23: the second actualization finished without help',
         pa.status.maintenanceTask() is None)

# ===== final =====

ck.section('final')
st, out = admin.json('GET', '/api/folders')
ck.check('server is alive after all feature checks', st == 200, (st, out))
ck.finish('feature checks')
