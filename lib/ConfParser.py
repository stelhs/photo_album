from common import *
from Syslog import *
import os
import json

class ConfParser():
    """The reader of the configuration files of the project (7.x).

    A JSON with #-comments: strips the comments, parses the document
    into dictionaries named by section, keeps the directory of the
    configs (from .configs_dir next to the program or "configs/").
    """
    class Error(Exception):
        pass

    def __init__(s):
        s._name = 'confParser'
        s.log = Syslog('Conf')
        s.confDirectory = "configs/"
        try:
            s.confDirectory = fileGetContent(".configs_dir")
        except:
            pass

    def name(s):
        return s._name


    def stripComments(s, text):
        """Returns the strip comments.

        Args:
            text (str): the text to work with
        Returns:
            str: the strip comments
        """
        stripped = ""
        lines = text.split("\n")
        for line in lines:
            pos = line.find('#')
            if pos != -1:
                line = line[:pos]
            stripped += "%s\n" % line
        return stripped


    def loadConfig(s, fileName):
        """Loads the config.

        Args:
            fileName (str): the name of the file
        Returns:
            dict: the load config
        """
        try:
            c = fileGetContent("%s/%s" % (s.confDirectory, fileName))
        except Exception as e:
            msg = "Can't loading config file %s: %s" % (fileName, e)
            s.log.err(msg)
            raise ConfParser.Error(msg) from e

        c = s.stripComments(c)
        try:
            conf = json.loads(c)
            return conf
        except json.JSONDecodeError as e:
            msg = "config file %s parse error: %s" % (fileName, e)
            s.log.err(msg)
            raise ConfParser.Error(msg) from e


    def hasConfig(s, fileName):
        """Answers whether a config file is there (7.2).

        Args:
            fileName (str): the name of the file inside the configs
                directory.
        Returns:
            bool: True when the file exists.
        """
        return os.path.isfile("%s/%s" % (s.confDirectory, fileName))


    def addConfig(s, var, fileName):
        """Adds the config.

        Args:
            var (str): the name of the variable
            fileName (str): the name of the file
        """
        conf = s.loadConfig(fileName)
        exec('s.%s = %s' % (var, conf))





    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
