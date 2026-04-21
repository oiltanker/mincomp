import os
from ....msys2.core import Pacman
def __mpReadPkgDesc(pkgDbDir: str) -> tuple[str, str, str]:
    descFile = os.path.join(pkgDbDir, Pacman._descFileName)
    if not os.path.exists(descFile): raise ValueError(f'No description file ("{Pacman._descFileName}") for package "{pkgDbDir}"')
    with open(descFile, 'r') as f:
        return *Pacman._readPkgDesc(f), pkgDbDir


def __loopBack(*args): return args
