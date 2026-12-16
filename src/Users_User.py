from Exceptions import *
from common import *


class UsersUser():
    def __init__(s, users, id, name, login, encPassword, isEnabled):
        s.users = users
        s._id = id
        s._name = name
        s._login = login
        s._encPassword = encPassword
        s._authCode = None
        s._authCodeExpiredTime = None
        s._isEnabled = isEnabled
        s._lastAccessTime = now()


    def name(s):
        return s._name


    def id(s):
        return s._id


    def login(s):
        return s._login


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
        timeout = s.users.conf.photoalbum.get('sessionTimeout', 30 * 60)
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


    def touch(s):
        s._lastAccessTime = now()


    def publicInfo(s):
        return {'name': s.name(), 'login': s.login()}


    def lock(s):
        s._isEnabled = False
        s.users.save()


    def unlock(s):
        s._isEnabled = True
        s.users.save()


    def changePassword(s, password=None):
        if not password:
            password = s.users.randomPassword()

        s._encPassword = s.users.sha256(password)
        s.users.save()
        print("Set new password: %s" % password)


    def __repr__(s):
        return "Users.User: %s" % s.name()
