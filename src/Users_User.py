from Exceptions import *
from common import *


class UsersUser():
    DEFAULT_OPTIONS = {'is_admin': False,
                       'can_view_private': False,
                       'read_only': False,
                       'folders': [],
                       'show_superprivate': True}

    def __init__(s, users, id, name, login, encPassword, isEnabled):
        s.users = users
        s._id = id
        s._name = name
        s._login = login
        s._encPassword = encPassword
        s._authCode = None
        s._authCodeExpiredTime = None
        s._isEnabled = isEnabled
        s._options = dict(UsersUser.DEFAULT_OPTIONS)
        s._options['folders'] = []
        s._lastAccessTime = now()


    def name(s):
        return s._name


    def setName(s, name):
        s._name = str(name)


    def id(s):
        return s._id


    def login(s):
        return s._login


    def setLogin(s, login):
        s._login = str(login)


    def encPassword(s):
        return s._encPassword


    def authCode(s):
        return s._authCode


    def authCodeExpiredTime(s):
        return s._authCodeExpiredTime


    def setSavedAuthCode(s, authCode, expiredTime):
        # authCode survives server restart so browser stays logged in
        s._authCode = authCode
        s._authCodeExpiredTime = expiredTime


    def setAuthCode(s, authCode):
        conf = s.users.conf.photoalbum
        if s.isAdmin():
            timeout = conf.get('adminSessionTimeout', 31536000)
        else:
            timeout = conf.get('sessionTimeout', 30 * 60)
        s._authCode = authCode
        s._authCodeExpiredTime = now() + timeout
        s.users.save()


    def isAuthCodeExpired(s):
        if not s._authCodeExpiredTime:
            return True
        return now() > s._authCodeExpiredTime


    def clearAuthCode(s):
        s._authCode = None
        s._authCodeExpiredTime = None
        s.users.save()


    def isEnabled(s):
        return s._isEnabled


    def setEnabled(s, value):
        s._isEnabled = bool(value)


    def touch(s):
        s._lastAccessTime = now()


    # ----- options -----

    def loadOptions(s, data):
        if not isinstance(data, dict):
            return
        s._options['is_admin'] = bool(data.get('is_admin', False))
        s._options['can_view_private'] = bool(
            data.get('can_view_private', False))
        s._options['read_only'] = bool(data.get('read_only', False))
        folders = data.get('folders', [])
        if isinstance(folders, str):
            folders = [folders]
        if not isinstance(folders, (list, tuple)):
            folders = []
        s._options['folders'] = [str(item).strip() for item in folders
                                 if str(item).strip()]
        s._options['show_superprivate'] = bool(
            data.get('show_superprivate', True))


    def options(s):
        return {'is_admin': bool(s._options['is_admin']),
                'can_view_private': bool(s._options['can_view_private']),
                'read_only': bool(s._options['read_only']),
                'folders': list(s._options['folders']),
                'show_superprivate': bool(s._options['show_superprivate'])}


    def setOptions(s, data):
        if isinstance(data, dict):
            current = s.options()
            if 'is_admin' in data:
                current['is_admin'] = bool(data['is_admin'])
            if 'can_view_private' in data:
                current['can_view_private'] = bool(
                    data['can_view_private'])
            if 'read_only' in data:
                current['read_only'] = bool(data['read_only'])
            if 'folders' in data:
                folders = data['folders']
                if isinstance(folders, str):
                    folders = [folders]
                if not isinstance(folders, (list, tuple)):
                    folders = []
                current['folders'] = [str(item).strip() for item in folders
                                      if str(item).strip()]
            if 'show_superprivate' in data:
                current['show_superprivate'] = bool(
                    data['show_superprivate'])
            s.loadOptions(current)
        s.users.save()


    def isAdmin(s):
        return bool(s._options['is_admin'])


    def canViewPrivate(s):
        return bool(s._options['can_view_private'])


    def readOnly(s):
        # read_only does not apply to administrator (6.5)
        if s.isAdmin():
            return False
        return bool(s._options['read_only'])


    def folders(s):
        return list(s._options['folders'])


    def showSuperprivate(s):
        # the checkbox has sense only for administrator (4.3)
        if not s.isAdmin():
            return False
        return bool(s._options['show_superprivate'])


    def setShowSuperprivate(s, value):
        s._options['show_superprivate'] = bool(value)
        s.users.save()


    # ----- info -----

    def publicInfo(s):
        return {'name': s.name(),
                'login': s.login(),
                'isAdmin': s.isAdmin(),
                'read_only': s.readOnly(),
                'folders': s.folders(),
                'can_view_private': s.canViewPrivate(),
                'show_superprivate': s.showSuperprivate()}


    def adminInfo(s):
        return {'id': s.id(),
                'name': s.name(),
                'login': s.login(),
                'is_enabled': s.isEnabled(),
                'options': s.options()}


    def lock(s):
        s._isEnabled = False
        s._authCode = None
        s._authCodeExpiredTime = None
        s.users.save()


    def unlock(s):
        s._isEnabled = True
        s.users.save()


    def changePassword(s, password=None, keepAuthCode=False):
        if not password:
            password = s.users.randomPassword()

        s._encPassword = s.users.sha256(password)
        if not keepAuthCode:
            s._authCode = None
            s._authCodeExpiredTime = None
        s.users.save()
        print("Set new password: %s" % password)


    def __repr__(s):
        return "Users.User: %s" % s.name()
