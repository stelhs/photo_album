import sys, os, time, code
sys.path.append('lib/')
sys.path.append('src/')


# Auto complete
from math import *
import rlcompleter, readline, atexit
readline.parse_and_bind('tab:complete')


# History
history_file = '.photoalbum_python_history'
try:
    readline.read_history_file(history_file)
    readline.set_history_length(1000)
except FileNotFoundError:
    pass


# Application
from Application import *


def say(text):
    """Prints one start-up step to stdout (before the console prompt).

    The start-up of the program happens before the python console
    shows its prompt, so the user has to see what is being done: the
    config, the storage, the actualization and the HTTP server.

    Args:
        text (str): what is being done now (Russian, for the user).
    """
    print("photoalbum: %s" % text)
    sys.stdout.flush()


say("starting, python %s" % sys.version.split()[0])
# 17.9: the storage is scanned after the HTTP server starts: the site
# answers at once and the actualization is visible (and stoppable) as
# the task of the site
pa = Application(progress=say, deferActualize=True)


# Exit callback
def exitCb():
    say("stopping")
    readline.write_history_file(history_file)
    pa.destroy()

atexit.register(exitCb)


# Console
class AppConsole(code.InteractiveConsole):
    """The python console of the photo album (the main loop of the app).

    Runs the interactive interpreter with the application objects in
    scope: the repository is managed through `pa`
    (see project_architecture.txt, "Работа из Python-консоли").
    """

    def __init__(s, locals=None):
        """Creates the console with the given names in scope.

        Args:
            locals (dict or None): the names visible in the console.
        """
        super().__init__(locals=locals)

    def name(s):
        """The name of the console object.

        Returns:
            str: always 'console'.
        """
        return 'console'

    def interact(s):
        """Runs the interactive loop with the banner and the prompts.

        Returns:
            any: the interact
        """
        banner = "\nPhoto album http server: %s" % pa.ui.httpServer.addr()
        banner += "\nType 'pa' to interact with the Application instance\n"
        banner += "Example: pa.albums.byName('bunkery/granit')\n"
        banner += "Docs: project_architecture.txt, section 11 "
        banner += "(the Python console)\n"

        sys.ps1 = 'photoalbum >>> '
        sys.ps2 = 'photoalbum ... '
        return super().interact(banner=banner)

    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())


console = AppConsole(locals())
say("console is ready, type pa")
try:
    console.interact()
finally:
    # Ctrl+D (EOF) or exit() ends the console. The script may be started
    # with "python3 -i", in that case python would enter its own REPL
    # after the script ends and the process would survive the first
    # Ctrl+D. Clean up and terminate the process right here.
    try:
        exitCb()
    finally:
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:
            pass
        os._exit(0)
