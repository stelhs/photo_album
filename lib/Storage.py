import threading, json
from Syslog import *
from common import *
import copy


class Storage():
    class Error(Exception):
        pass
    class ValueError(Error):
        pass
    class KeyAlreadyRegistred(Error):
        pass
    class KeyNotRegistred(Error):
        pass
    class ObserverAlreadyRegistred(Error):
        pass


    def __init__(s, fileName, storageDir):
        s._dir = storageDir
        s.log = Syslog('Storage_%s' % fileName)
        s._fileName = "%s/%s" % (s._dir, fileName)
        s.observers = {}
        s._data = {}
        s.keys = {}
        s._lock = threading.Lock()
        s.load()


    def load(s):
        try:
            s._data = json.loads(str(fileGetContent(s._fileName)))
        except FileError as e:
            s.log.info("storage file '%s' can't read: %s" % (s._fileName, e))
        except json.JSONDecodeError as e:
            s.log.info("storage file '%s' parse error: %s" % (s._fileName, e))


    def updateByDict(s, data):
        with s._lock:
            s._data = data
        for keyPath, key in s.keys.items():
            key.reset()
        s.save()


    def dict(s):
        return s._data


    def json(s):
        return json.dumps(s._data, indent=4)


    def save(s):
        try:
            with s._lock:
                jsonString = s.json()
                filePutContent(s._fileName, jsonString)
        except FileError as e:
            raise Storage.Error(s.log,
                    "Can't write storage file '%s': %s" % (s._fileName, e)) from e


    def registerObserver(s, name, cb):
        if name in s.observers:
            raise Storage.ObserverAlreadyRegistred("storage observer %s "
                                                   "already registred" % name)
        s.observers[name] = cb


    def registerKey(s, keyPath, default, minVal = None, maxVal = None):
        with s._lock:
            if keyPath in s.keys:
                raise Storage.KeyAlreadyRegistred("key %s already registred" % keyPath)

            key = Storage.Key(s, keyPath, default, minVal, maxVal)
            s.keys[keyPath] = key
            return key


    def keyByName(s, keyPath):
        if keyPath not in s.keys:
            raise s.KeyNotRegistred('key %s is not registred' % keyPath)
        return s.keys[keyPath]


    def __repr__(s):
        text = "Storage: %s/%s\n" % (s._dir, s._fileName)
        for keyPath, key in s.keys.items():
            text += "\t%s\n" % key
        text += "Storage observers:\n"
        for name, cb in s.observers.items():
            text += "\t%s\n" % name
        return text


    def destroy(s):
        with s._lock:
            return


    class Key():
        def __init__(s, storage, keyPath, default, minVal, maxVal):
            s.storage = storage
            s.keyPath = keyPath
            items = [item for item in keyPath.split('/') if item]
            s.path = items[:-1]
            s._name = items[-1:][0]
            s.default = default
            s.minVal = minVal
            s.maxVal = maxVal
            s.observers = {}
            s.reset()


        def reset(s):
            s.branch = s.storage.dict()
            for pathItem in s.path:
                if pathItem not in s.branch:
                    s.branch[pathItem] = {}
                s.branch = s.branch[pathItem]

            if s._name not in s.branch:
                s.branch[s._name] = s.default


        def set(s, val):
            with s.storage._lock:
                try:
                    if s.minVal and val < s.minVal:
                        raise Storage.ValueError("Value %s must be more then %s" % (val, s.minVal))
                    if s.maxVal and val > s.maxVal:
                        raise Storage.ValueError("Value %s must be less then %s" % (val, s.maxVal))
                except TypeError:
                    raise Storage.ValueError("Value %s must be numeric" % val)

                if isinstance(val, list):
                    val = copy.deepcopy(val)

                if val == s.branch[s._name]:
                    return
                s.branch[s._name] = val
            s.storage.save()
            for _,cb in s.observers.items():
                cb(val)
            for _,cb in s.storage.observers.items():
                cb(s._name, val)


        def val(s):
            if isinstance(s.branch[s._name], list):
                return copy.deepcopy(s.branch[s._name])
            return s.branch[s._name]


        def registerObserver(s, name, cb):
            s.observers[name] = cb


        def __repr__(s):
            return "Storage.Key %s: %s" % (s._name, str(s.branch[s._name]))


