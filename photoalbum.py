import sys, os, code
from asyncio.tasks import sleep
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
from PhotoAlbum import *
pa = PhotoAlbum()


# Exit callback
def exitCb():
    print("call exitCb")
    readline.write_history_file(history_file)
    pa.destroy()

atexit.register(exitCb)


# Console
class AppConsole(code.InteractiveConsole):
    def __init__(s, locals=None):
        super().__init__(locals=locals)

    def interact(s):
        banner = "\nPhoto album http server: %s" % pa.ui.httpServer.addr()
        banner += "\nType 'pa' to interact with PhotoAlbum instance\n"
        banner += "Example: pa.albums.create('My album', 'description')\n"

        sys.ps1 = 'photoalbum >>> '
        sys.ps2 = 'photoalbum ... '
        super().interact(banner=banner)

console = AppConsole(locals())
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
