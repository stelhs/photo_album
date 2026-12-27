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
    """The collection of the users of the album (9.x).

    Owns users.json: registration, lookup by login, id or auth code,
    enabling and disabling, passwords (sha256), the first
    administrator, saving to the file. Users are the UsersUser
    entities; the sessions and the options of a user are value
    objects (Session, Options).
    """
    def __init__(s, pa):
        """Creates the object.

        Args:
            pa (Application): the application object: config, log, users,
                             albums, status and the UI
        """
        s._name = 'users'
        s.pa = pa
        s.conf = pa.conf
        s.fileName = "%s/users.json" % s.conf.photoalbum['storageDir']
        s.list = []
        s.lock = threading.RLock()
        s.load()

        if not s.list:
            s.createDefaultUser()
        s.ensureAdmin()

    def name(s):
        return s._name


    def load(s):
        """Loads the object.
        """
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
        """Saves the object.

        (18.1) The file is written under the collection lock and
        atomically (a temporary file of its own name plus a rename):
        several devices log in at the same time, and a shared temporary
        file would lose or break the sessions of each other.
        """
        with s.lock:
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
            filePutAtomic(s.fileName, content)


    def ensureAdmin(s):
        """Ensures the admin.
        """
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
        """Creates the default user.
        """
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
        """Returns the enabled users.
        Returns:
            list: the enabled users
        """
        return [user for user in s.list if user.isEnabled()]


    def sha256(s, str):
        """Returns the sha256.

        Args:
            str (str): the text to work with
        Returns:
            str: the sha256
        """
        strBytes = str.encode('utf-8')
        sha256 = hashlib.sha256()
        sha256.update(strBytes)
        return sha256.hexdigest()


    def randomPassword(s, len=10):
        """Returns the random password.

        Args:
            len (int): the length to take
        Returns:
            str: the random password
        """
        characters = string.ascii_letters + string.digits
        password = ''.join(random.choice(characters) for _ in range(len))
        return password


    def randomAuthCode(s):
        """Returns the random auth code.
        Returns:
            str: the random auth code
        """
        return uuid.uuid4().hex + uuid.uuid4().hex[:8]


    def register(s, name, login, password=None, quiet=False, options=None):
        """Registers the object.

        Args:
            name (str): the name (of the link, of the album or of the file it
                        is about)
            login (str): the login of the user
            password (str): the password of the user
            quiet (bool): True to say nothing to the user
            options (dict): the permissions of the user: is_admin,
                            can_view_private, read_only, folders,
                            show_superprivate
        Returns:
            UsersUser: the register
        """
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
        """Returns the user by login rc.

        The login is compared after the trim and without the case: a
        phone keyboard writes "Subway" or adds a trailing space, and
        that must be the same user (18.1).

        Args:
            login (str): the login of the user
        Returns:
            UsersUser or None: the user by login rc
        """
        wanted = s.loginKey(login)
        if not wanted:
            return None
        for user in s.list:
            if s.loginKey(user.login()) == wanted:
                return user
        return None


    def loginKey(s, login):
        """The key of a login for the comparison (18.1).

        Args:
            login (str): the login as it was typed or stored
        Returns:
            str: the trimmed login in the lower case, '' for an empty one
        """
        return str(login or '').strip().lower()


    def userById(s, id):
        """Returns the user by id.

        Args:
            id (str): the identifier of the object
        Returns:
            int: the user by id
        """
        try:
            id = int(id)
        except (TypeError, ValueError):
            raise UserNotRegistredError("user %s is not registred" % id)
        for user in s.list:
            if user.id() == id:
                return user
        raise UserNotRegistredError("user %s is not registred" % id)


    def userByLoginAndPassword(s, login, password):
        """Returns the user by login and password.

        Args:
            login (str): the login of the user
            password (str): the password of the user
        Returns:
            UsersUser: the user by login and password
        """
        encPassword = s.sha256(password)
        for user in s.enabledUsers():
            if user.login() == login and user.encPassword() == encPassword:
                return user
        raise UserNotRegistredError("Login or password is not correct")


    def userByAuthCode(s, authCode):
        """Returns the user by auth code.

        Args:
            authCode (str): the auth code.
        Returns:
            str: the user by auth code
        """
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
        """Returns the user by login.

        Args:
            login (str): the login of the user
        Returns:
            str: the user by login
        """
        for user in s.list:
            if user.login() == login:
                return user
        raise UserNotRegistredError("user %s is not registred" % login)


    def userByName(s, name):
        """Returns the user by name.

        Args:
            name (str): the name (of the link, of the album or of the file it
                        is about)
        Returns:
            str: the user by name
        """
        for user in s.list:
            if user.name() == name:
                return user
        raise UserNotRegistredError("user %s is not registred" % name)


    def byName(s, name):
        """A user by the name of the console call (27.x).

        Args:
            name (str): the name of the user, a login or an id.
        Returns:
            UsersUser: the user object.
        Raises:
            UserNotRegistredError: no user with that name, login or id.
        """
        for user in s.list:
            if user.name() == name:
                return user
        for user in s.list:
            if user.login() == name:
                return user
        try:
            return s.userById(int(name))
        except (TypeError, ValueError, UserNotRegistredError):
            raise UserNotRegistredError("user %s is not registred" % name)

    def names(s):
        """The names and logins of all users (a hint for the console).

        Returns:
            list: strings "name (login)" for every user.
        """
        return ['%s (%s)' % (user.name(), user.login()) for user in s.list]

    def removeUser(s, login):
        """Removes the user.

        Args:
            login (str): the login of the user
        """
        user = s.userByLogin(login)
        with s.lock:
            s.list.remove(user)
            s.save()


    def updateUser(s, id, name=None, login=None, password=None,
                   isEnabled=None, options=None):
        """Updates the user.

        Args:
            id (str): the identifier of the object
            name (str): the name (of the link, of the album or of the file it
                        is about)
            login (str): the login of the user
            password (str): the password of the user
            isEnabled (bool): True when the user is enabled (may log in)
            options (dict): the permissions of the user: is_admin,
                            can_view_private, read_only, folders,
                            show_superprivate
        Returns:
            UsersUser: the update user
        """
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
        """Deletes the user.

        Args:
            id (str): the identifier of the object
        Returns:
            UsersUser: the delete user
        """
        with s.lock:
            user = s.userById(id)
            s.list.remove(user)
            s.save()
            return user


    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())


from Users_User import UsersUser
Users.User = UsersUser
