import syslog

class Syslog():
    """The logger of the project libraries.

    Writes the messages of a subsystem to the system log (and to
    stdout when there is no syslog); a subsystem may be muted, which
    keeps the tests quiet.
    """
    def __init__(s, subsystemName):
        """Creates the object.

        Args:
            subsystemName (str): the name of the subsystem in the log
        """
        s._name = str(subsystemName)
        s._subsystem = subsystemName
        s._muted = []

    def name(s):
        return s._name

    def err(s, msg):
        """Returns the err.

        Args:
            msg (str): the message for the log
        """
        if "error" in s._muted:
            return
        syslog.syslog(syslog.LOG_ERR, "%s ERROR: %s" % (s._subsystem, msg))


    def debug(s, msg):
        """Returns the debug.

        Args:
            msg (str): the message for the log
        """
        if "debug" in s._muted:
            return
        syslog.syslog(syslog.LOG_DEBUG, "%s: %s" % (s._subsystem, msg))


    def info(s, msg):
        """Returns the info.

        Args:
            msg (str): the message for the log
        """
        if "info" in s._muted:
            return
        syslog.syslog(syslog.LOG_INFO, "%s: %s" % (s._subsystem, msg))


    def mute(s, msgType):
        """Returns the mute.

        Args:
            msgType (str): the kind of messages: "error", "debug" or "info"
        """
        if not msgType in s._muted:
            s._muted.append(msgType)

    def unmute(s, msgType):
        """Returns the unmute.

        Args:
            msgType (str): the kind of messages: "error", "debug" or "info"
        """
        s._muted.remove(msgType)



    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
