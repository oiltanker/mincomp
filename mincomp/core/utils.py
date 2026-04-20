import os
import sys
import threading
from urllib import request

__all__ = [
    'download_file',
    'writeStdout',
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