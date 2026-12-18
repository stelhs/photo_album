import hashlib
import random
import string
import threading
import uuid
import json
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


    def load(s):
        try:
            data = json.loads(fileGetContent(s.fileName))
        except (FileError, json.JSONDecodeError) as e:
            s.pa.log.info("users file %s is not loaded: %s" % (s.fileName, e))
            return

        for row in data.get('users', []):
            enabled = True if row.get('is_enabled', 1) else False
            user = Users.User(s, row['id'], row['name'], row['login'],
                              row['password'], enabled)
            user.setSavedAuthCode(row.get('authCode'),
                                  row.get('authCodeExpired'))
            s.list.append(user)


    def save(s):
        data = {'users': []}
        for user in s.list:
            data['users'].append({'id': user.id(),
                                  'name': user.name(),
                                  'login': user.login(),
                                  'password': user.encPassword(),
                                  'is_enabled': 1 if user.isEnabled() else 0,
                                  'authCode': user.authCode(),
                                  'authCodeExpired':
                                      user.authCodeExpiredTime()})
        content = json.dumps(data, indent=4, ensure_ascii=False)
        tmpName = "%s.tmp" % s.fileName
        filePutContent(tmpName, content)
        os.replace(tmpName, s.fileName)


    def createDefaultUser(s):
        conf = s.conf.photoalbum.get('defaultUser', {})
        name = conf.get('name', 'Administrator')
        login = conf.get('login', 'admin')
        password = conf.get('password', 'admin')
        s.register(name, login, password, quiet=True)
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


    def register(s, name, login, password=None, quiet=False):
        with s.lock:
            if s.userByLoginRc(login):
                raise UserNotRegistredError(
                    "user %s is already registred" % login)

            if not password:
                password = s.randomPassword()
            encPassword = s.sha256(password)

            nextId = 1
            for user in s.list:
                nextId = max(nextId, user.id() + 1)

            user = Users.User(s, nextId, name, login, encPassword, True)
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


    def userByLoginAndPassword(s, login, password):
        encPassword = s.sha256(password)
        for user in s.enabledUsers():
            if user.login() == login and user.encPassword() == encPassword:
                return user
        raise UserNotRegistredError("Login or password is not correct")


    def userByAuthCode(s, authCode):
        for user in s.enabledUsers():
            if user.authCode() != authCode:
                continue
            if user.isAuthCodeExpired():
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


    def __repr__(s):
        text = "List of users:\n"
        for user in s.list:
            text += "\t%s %s\n" % (user.login(),
                                   "" if user.isEnabled() else "blocked")
        return text


from Users_User import UsersUser
Users.User = UsersUser
