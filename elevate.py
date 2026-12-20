"""Request Windows administrator rights before the installer or main window starts."""

import ctypes
import os
import subprocess
import sys
from pathlib import Path


def is_admin():
    if os.name != 'nt':
        return True
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def ensure_admin():
    """Relaunch elevated when needed. Return False if the user declines UAC."""
    if is_admin():
        return True
    if getattr(sys, 'frozen', False):
        executable = sys.executable
        params = subprocess.list2cmdline(sys.argv[1:])
    else:
        executable = sys.executable
        params = subprocess.list2cmdline([str(Path(sys.argv[0]).resolve()), *sys.argv[1:]])
    result = ctypes.windll.shell32.ShellExecuteW(
        None, 'runas', executable, params, str(Path.cwd()), 1)
    if result <= 32:
        return False
    sys.exit(0)
