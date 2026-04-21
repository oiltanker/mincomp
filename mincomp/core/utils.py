import os
import sys
import threading
from urllib import request

__all__ = [
    'download_file',
    'writeStdout',
    'getDataDir',
]

def download_file(url, dest):
    if os.path.exists(dest):
        raise ValueError(f'Cannot download as "{dest}", destination already exists')
    print(f'Downloading {url} -> {dest}')
    request.urlretrieve(url, dest)

__stdoutLock = threading.Lock()
def writeStdout(value: bytes):
    global __stdoutLock
    with __stdoutLock:
        sys.stdout.buffer.write(value)
        sys.stdout.buffer.flush()

DATA_DIR_NAME = 'mincomp'
def getDataDir() -> str:
    from pathlib import Path

    if sys.platform == "win32":
        base = os.getenv("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:  # Linux / Unix
        base = os.getenv("XDG_DATA_HOME") or Path.home() / ".local" / "share"

    dataPath = str(Path(base) / DATA_DIR_NAME)
    if not os.path.exists(dataPath): os.makedirs(dataPath)
    return dataPath