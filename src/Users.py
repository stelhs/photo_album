import hashlib
import random
import string
import threading
import uuid
import json
import os
from Exceptions import *
from common import *


class Users():
    def __init__(s, pa):
        s.pa = pa
        s.conf = pa.conf
        s.fileName = "%s/users.json" % s.conf.photoalbum['storageDir']
        s.list = []
        s.lock = threading.RLock()
        s.load()

        if not s.list:
            s.createDefaultUser()
        s.ensureAdmin()


    def load(s):
        try:
            data = json.loads(fileGetContent(s.fileName))
        except (FileError, json.JSONDecodeError) as e:
            s.pa.log.info("users file %s is not loaded: %s" % (
                          s.fileName, e))
            return

        for row in data.get('users', []):
            enabled = True if row.get('is_enabled', 1) else False
            user = Users.User(s, row['id'], row['name'], row['login'],
                              row['password'], enabled)
            user.setSavedAuthCode(row.get('authCode'),
                                  row.get('authCodeExpired'),
                                  row.get('authCodes'))
            user.loadOptions(row.get('options'))
            s.list.append(user)


    def save(s):
        data = {'users': []}
        for user in s.list:
            data['users'].append({'id': user.id(),
                                  'name': user.name(),
                                  'login': user.login(),
                                  'password': user.encPassword(),
                                  'is_enabled': 1 if user.isEnabled() else 0,
                                  'authCodes': user.sessions(),
                                  'authCode': user.authCode(),
                                  'authCodeExpired':
                                      user.authCodeExpiredTime(),
                                  'options': user.options()})
        content = json.dumps(data, indent=4, ensure_ascii=False)
        tmpName = "%s.tmp" % s.fileName
        filePutContent(tmpName, content)
        os.replace(tmpName, s.fileName)


    def ensureAdmin(s):
        # D6: administrator is a user with options.is_admin=true. If there
        # is no administrator, defaultUser (or first enabled user) becomes
        # one and users.json is saved again.
        for user in s.list:
            if user.isAdmin():
                return
        if not s.list:
            return
        chosen = None
        login = s.conf.photoalbum.get('defaultUser', {}).get('login')
        if login:
            chosen = s.userByLoginRc(login)
        if chosen is None:
            enabled = s.enabledUsers()
            chosen = enabled[0] if enabled else s.list[0]
        chosen.setOptions({'is_admin': True})
        s.pa.log.info("users: %s is assigned as administrator" %
                      chosen.login())


    def createDefaultUser(s):
        conf = s.conf.photoalbum.get('defaultUser', {})
        name = conf.get('name', 'Administrator')
        login = conf.get('login', 'admin')
        password = conf.get('password', 'admin')
        s.register(name, login, password, quiet=True,
                   options={'is_admin': True})
        print("Photo album: default user is created:\n"
              "\tlogin: %s\n"
              "\tpassword: %s" % (login, password))


    def enabledUsers(s):
        return [user for user in s.list if user.isEnabled()]


    def sha256(s, str):
        strBytes = str.encode('utf-8')
        sha256 = hashlib.sha256()
        sha256.update(strBytes)
        return sha256.hexdigest()


    def randomPassword(s, len=10):
        characters = string.ascii_letters + string.digits
        password = ''.join(random.choice(characters) for _ in range(len))
        return password


    def randomAuthCode(s):
        return uuid.uuid4().hex + uuid.uuid4().hex[:8]


    def register(s, name, login, password=None, quiet=False, options=None):
        with s.lock:
            login = str(login or '').strip()
            if not login:
                raise UserNotRegistredError("login can't be empty")
            if s.userByLoginRc(login):
                raise UserNotRegistredError("login %s is already taken" % login)

            if not password:
                password = s.randomPassword()
            encPassword = s.sha256(password)

            nextId = 1
            for user in s.list:
                nextId = max(nextId, user.id() + 1)

            user = Users.User(s, nextId, str(name or '').strip() or login,
                              login, encPassword, True)
            user.loadOptions(options)
            s.list.append(user)
            s.save()

            if not quiet:
                print("registred new user %s:\n"
                      "\tlogin: %s\n"
                      "\tpassword: %s\n" % (name, login, password))
            return user


    def userByLoginRc(s, login):
        for user in s.list:
            if user.login() == login:
                return user
        return None


    def userById(s, id):
        try:
            id = int(id)
        except (TypeError, ValueError):
            raise UserNotRegistredError("user %s is not registred" % id)
        for user in s.list:
            if user.id() == id:
                return user
        raise UserNotRegistredError("user %s is not registred" % id)


    def userByLoginAndPassword(s, login, password):
        encPassword = s.sha256(password)
        for user in s.enabledUsers():
            if user.login() == login and user.encPassword() == encPassword:
                return user
        raise UserNotRegistredError("Login or password is not correct")


    def userByAuthCode(s, authCode):
        # a user may have several sessions (logged in from different
        # devices) - search the code among all of them
        if not authCode:
            raise UserNotAuthorized("User authCode incorrect")
        for user in s.enabledUsers():
            if not user.hasAuthCode(authCode):
                continue
            if user.isAuthCodeExpired(authCode):
                raise UserNotAuthorized("User authCode is expired")
            if not user.isEnabled():
                raise UserNotAuthorized("User blocked")
            return user
        raise UserNotAuthorized("User authCode incorrect")


    def userByLogin(s, login):
        for user in s.list:
            if user.login() == login:
                return user
        raise UserNotRegistredError("user %s is not registred" % login)


    def userByName(s, name):
        for user in s.list:
            if user.name() == name:
                return user
        raise UserNotRegistredError("user %s is not registred" % name)


    def removeUser(s, login):
        user = s.userByLogin(login)
        with s.lock:
            s.list.remove(user)
            s.save()


    def updateUser(s, id, name=None, login=None, password=None,
                   isEnabled=None, options=None):
        # Change user record. Password change and deactivation clear
        # all sessions of the user (D13), so every device is logged out.
        with s.lock:
            user = s.userById(id)
            if name is not None:
                name = str(name).strip()
                if name:
                    user.setName(name)
            if login is not None:
                login = str(login).strip()
                if not login:
                    raise UserNotRegistredError("login can't be empty")
                other = s.userByLoginRc(login)
                if other is not None and other.id() != user.id():
                    raise UserNotRegistredError("login %s is already taken" % login)
                user.setLogin(login)
            if password:
                user.changePassword(password)
            if isEnabled is not None:
                user.setEnabled(bool(isEnabled))
                if not user.isEnabled():
                    user.clearAuthCode()
            if isinstance(options, dict):
                current = user.options()
                for key in ('is_admin', 'can_view_private', 'read_only',
                            'folders', 'show_superprivate'):
                    if key in options:
                        current[key] = options[key]
                user.loadOptions(current)
            s.save()
            return user


    def deleteUser(s, id):
        with s.lock:
            user = s.userById(id)
            s.list.remove(user)
            s.save()
            return user


    def __repr__(s):
        text = "List of users:\n"
        for user in s.list:
            text += "\t%s %s\n" % (user.login(),
                                   "" if user.isEnabled() else "blocked")
        return text


from Users_User import UsersUser
Users.User = UsersUser
