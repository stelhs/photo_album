from Exceptions import *
from common import *


from Options import Options


class UsersUser():
    """One user of the album: the entity with identity and sessions (9.x).

    Holds the login, the password hash, the name, the enabled state,
    the browser sessions (an auth code per device, so several devices
    may be logged in at once) and the permissions (an Options value
    object: administrator, private objects, read only, folder scope,
    super private). Gives the public and the administrator JSON of
    the user.
    """
    DEFAULT_OPTIONS = {'is_admin': False,
                       'can_view_private': False,
                       'read_only': False,
                       'folders': [],
                       'show_superprivate': True}

    def __init__(s, users, id, name, login, encPassword, isEnabled):
        """Creates the object.

        Args:
            users (Users): the users.
            id (str): the identifier of the object
            name (str): the name (of the link, of the album or of the file it
                        is about)
            login (str): the login of the user
            encPassword (str): the sha256 hash of the password
            isEnabled (bool): True when the user is enabled (may log in)
        """
        s.users = users
        s._id = id
        s._name = name
        s._login = login
        s._encPassword = encPassword
        # User sessions (several simultaneous logins are possible:
        # a computer, a phone, etc.). The list holds items
        # {'code': str, 'expired': float}.
        s._sessions = []
        s._isEnabled = isEnabled
        s._options = dict(UsersUser.DEFAULT_OPTIONS)
        s._options['folders'] = []
        s._lastAccessTime = now()


    def name(s):
        return s._name


    def setName(s, name):
        """Sets the name of the user.

        Args:
            name (str): the name (of the link, of the album or of the file it
                        is about)
        """
        s._name = str(name)


    def id(s):
        return s._id


    def login(s):
        return s._login


    def setLogin(s, login):
        """Sets the login.

        Args:
            login (str): the login of the user
        """
        s._login = str(login)


    def encPassword(s):
        return s._encPassword


    def sessions(s):
        """Returns the sessions.
        Returns:
            list: the sessions
        """
        return [{'code': item['code'], 'expired': item['expired']}
                for item in s._sessions]


    def authCode(s):
        """Returns the auth code.
        Returns:
            str: the auth code
        """
        # the last issued code (compatibility with the old format)
        if not s._sessions:
            return None
        return s._sessions[-1]['code']


    def authCodeExpiredTime(s):
        """Returns the auth code expired time.
        Returns:
            int: the auth code expired time
        """
        if not s._sessions:
            return None
        return s._sessions[-1]['expired']


    def setSavedAuthCode(s, authCode, expiredTime, sessions=None):
        """Sets the saved auth code.

        Args:
            authCode (str): the auth code.
            expiredTime (int or None): the unix time when the code expires
            sessions (list or None): the sessions of the user (code and expiry)
        """
        # authCode survives server restart so browser stays logged in
        s._sessions = []
        if sessions:
            for item in sessions:
                if not isinstance(item, dict):
                    continue
                code = item.get('code')
                if not code:
                    continue
                s._sessions.append({'code': str(code),
                                    'expired': item.get('expired')})
        elif authCode:
            # old users.json format: a single code
            s._sessions.append({'code': authCode, 'expired': expiredTime})


    def pruneSessions(s):
        """Prunes the sessions.
        """
        # drops expired sessions without saving the file
        timeNow = now()
        s._sessions = [item for item in s._sessions
                       if item.get('expired') and
                       item['expired'] > timeNow]


    def setAuthCode(s, authCode):
        """Sets the auth code.

        Args:
            authCode (str): the auth code.
        """
        conf = s.users.conf.photoalbum
        if s.isAdmin():
            timeout = conf.get('adminSessionTimeout', 31536000)
        else:
            timeout = conf.get('sessionTimeout', 30 * 60)
        s.pruneSessions()
        s._sessions.append({'code': authCode,
                            'expired': now() + timeout})
        s.users.save()


    def hasAuthCode(s, authCode):
        """Answers whether the object has auth code.

        Args:
            authCode (str): the auth code.
        Returns:
            bool: True when the object has auth code
        """
        if not authCode:
            return False
        for item in s._sessions:
            if item.get('code') == authCode:
                return True
        return False


    def isAuthCodeExpired(s, authCode=None):
        """Answers whether the object is auth code expired.

        Args:
            authCode (str): the auth code.
        Returns:
            bool: True when the object is auth code expired
        """
        if authCode is None:
            if not s._sessions:
                return True
            authCode = s._sessions[-1]['code']
        for item in s._sessions:
            if item.get('code') != authCode:
                continue
            if not item.get('expired'):
                return True
            return now() > item['expired']
        return True


    def removeAuthCode(s, authCode):
        """Removes the auth code.

        Args:
            authCode (str): the auth code.
        """
        # finishes a single session (logout on one device)
        s._sessions = [item for item in s._sessions
                       if item.get('code') != authCode]
        s.users.save()


    def clearAuthCode(s):
        """Clears the auth code.
        """
        # finishes all sessions of the user
        s._sessions = []
        s.users.save()


    def isEnabled(s):
        return s._isEnabled


    def setEnabled(s, value):
        """Sets the enabled.

        Args:
            value (bool): True to turn the option on, False to turn it off
        """
        s._isEnabled = bool(value)


    def touch(s):
        """Touches the object.
        """
        s._lastAccessTime = now()


    # ----- options -----

    def loadOptions(s, data):
        """Loads the options.

        Args:
            data (dict): a plain dictionary of fields (the JSON of a file or of
                         a request)
        """
        # 27.x: the permissions are a Users.Options value object
        if not isinstance(data, dict):
            return
        s._options = Options(data)


    def options(s):
        return s._options


    def setOptions(s, data):
        """Sets the options.

        Args:
            data (dict): a plain dictionary of fields (the JSON of a file or of
                         a request)
        """
        if isinstance(data, dict):
            s._options = s._options.updated(data)
        s.users.save()


    def isAdmin(s):
        """Answers whether the object is admin.
        Returns:
            bool: True when the object is admin
        """
        return s._options.isAdmin()


    def canViewPrivate(s):
        """Answers whether it can view private.
        Returns:
            bool: True when can view private
        """
        return s._options.canViewPrivate()


    def readOnly(s):
        """Reads the only.
        Returns:
            bool: True or False: the answer of the check "read only"
        """
        return s._options.readOnly()


    def folders(s):
        """Returns the folders.
        Returns:
            list: the folders
        """
        return list(s._options.folderScope())


    def folderScope(s):
        """Returns the folder scope.
        Returns:
            UsersUserScope: the albums the user may work in
        """
        return s._options.folderScope()


    def showSuperprivate(s):
        """Returns the show superprivate.
        Returns:
            bool: True or False: the answer of the check "show superprivate"
        """
        return s._options.showSuperprivate()


    def albumColumns(s):
        """How many columns of the folder cards the user wants (11.11).

        Returns:
            int: 1, 2 or 3 (1 by default).
        """
        return s._options.albumColumns()

    def setAlbumColumns(s, columns):
        """Changes the number of columns of the folder cards (11.11).

        Args:
            columns (any): the number asked by the client: 1, 2 or 3.
        """
        s._options = s._options.setAlbumColumns(columns)
        s.users.save()

    def setShowSuperprivate(s, value):
        """Sets the show superprivate.

        Args:
            value (bool): True to turn the option on, False to turn it off
        """
        s._options['show_superprivate'] = bool(value)
        s.users.save()


    # ----- info -----

    def publicInfo(s):
        """Returns the public info.
        Returns:
            dict: the public info
        """
        return {'name': s.name(),
                'login': s.login(),
                'isAdmin': s.isAdmin(),
                'read_only': s.readOnly(),
                'folders': s.folders(),
                'can_view_private': s.canViewPrivate(),
                'show_superprivate': s.showSuperprivate(),
                'columns': s.albumColumns()}


    def adminInfo(s):
        """Returns the admin info.
        Returns:
            dict: the admin info
        """
        return {'id': s.id(),
                'name': s.name(),
                'login': s.login(),
                'is_enabled': s.isEnabled(),
                'options': s.options().toJson()}


    def lock(s):
        """Locks the object.
        """
        s._isEnabled = False
        s._sessions = []
        s.users.save()


    def unlock(s):
        """Unlocks the object.
        """
        s._isEnabled = True
        s.users.save()


    def changePassword(s, password=None, keepAuthCode=False):
        """Returns the change password.

        Args:
            password (str): the password of the user
            keepAuthCode (bool): True to keep the other sessions of the user
        """
        if not password:
            password = s.users.randomPassword()

        s._encPassword = s.users.sha256(password)
        if not keepAuthCode:
            s._sessions = []
        s.users.save()
        print("Set new password: %s" % password)


    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())


from Users_User_Scope import UsersUserScope
UsersUser.Scope = UsersUserScope
