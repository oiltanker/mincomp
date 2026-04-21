import os
import re
from subprocess import DEVNULL, Popen, run, PIPE, STDOUT, CompletedProcess
import sys
import time
from typing import IO, Any, Iterable, Iterator
import tarfile
from concurrent.futures import ThreadPoolExecutor, as_completed, wait
import zstandard

from ..core.utils import *
from ..core.cache import *

__all__ = [
    'loadMsys2',

    'runBash',
    'which',
    'winPath',
    'msysPath',

    'PacmanError',
    'PacmanInstallError',
    'PacmanListError',
    'PacmanInfoError',
    'getPacman',

    'PkgConfError',
    'PkgConfListError',
    'PkgConfInfoError',
    'getPkgConf',

    'getNtldd',
]

PATH = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = '.cache.msys2.cfg'

MSYS_BASE_URL = 'https://github.com/msys2/msys2-installer/releases/download/2025-12-13/msys2-base-x86_64-20251213.tar.zst'
MSYS_BASE_FILE = 'msys2-base-x86_64-20251213.tar.zst'
MSYS_ROOT = 'msys64'
MSYS_MODE = 'clang64'

config: dict[str, Any] = None
bash_executable: str = None
cygpath_executable: str = None
ntldd_executable: str = None

bash_env = os.environ.copy()
bash_env['MSYSTEM'] = MSYS_MODE.upper()
def runBash(cmd, env=None, capture=False, stdin=None, check=False) -> CompletedProcess[bytes]:
    if bash_executable == None: raise ValueError('Cannot run command in bash, module is not initialized')
    if isinstance(cmd, str): bashCmd = cmd
    else:
        if len(cmd) == 1: bashCmd = cmd[0] if isinstance(cmd[0], str) else str(cmd[0])
        else: bashCmd = ' '.join(map(
            lambda c: f'"{c}"' if c.find(' ') != -1 else c,
            map(
                lambda c: c if isinstance(c, str) else str(c),
                cmd
            )
        ))
    proc = run([bash_executable, '-lc', bashCmd], env=bash_env if env is None else bash_env.update(env), stdout=PIPE, stderr=STDOUT, stdin=stdin if stdin else DEVNULL, shell=True)
    if not capture:
        writeStdout(proc.stdout)
        proc.stdout = None
    if check and proc.returncode != 0:
        raise RuntimeError(f'Failed running bash command: {" ".join(cmd)}')
    return proc
def which(tool) -> str:
    return runBash([f'cygpath -wm $(which {tool})'], capture=True, check=True).stdout.decode('utf-8').strip()
def winPath(path: str) -> str:
    if cygpath_executable == None: raise ValueError('Cannot run cygpath, module is not initialized')
    return run([cygpath_executable, '-wm', path], stdout=PIPE, stderr=STDOUT, stdin=DEVNULL, check=True).stdout.decode('utf-8').strip()
def msysPath(path: str) -> str:
    if cygpath_executable == None: raise ValueError('Cannot run cygpath, module is not initialized')
    return run([cygpath_executable, path], stdout=PIPE, stderr=STDOUT, stdin=DEVNULL, check=True).stdout.decode('utf-8').strip()


class BaseTool:
    def __init__(self, executable: str):
        self._executable = executable
    
    def run(self, cmd: str | Iterable, capture: bool = False, check: bool = False) -> tuple[int, str | None]:
        proc = Popen([self._executable, *((cmd,) if isinstance(cmd, str) else cmd)], stdout=PIPE, stdin=DEVNULL, stderr=STDOUT)
        if not capture:
            while proc.poll() == None:
                writeStdout(proc.stdout.read())
                time.sleep(0.01)
            writeStdout(proc.stdout.read())
            proc.stdout = None
        else:
            chunks = []
            while proc.poll() == None:
                chunk = proc.stdout.read()
                chunks.append(chunk)
                time.sleep(0.01)
            chunk = proc.stdout.read()
            chunks.append(chunk)
            proc.stdout = None
        if check and proc.returncode != 0:
            raise RuntimeError(f'Failed running command: {" ".join(cmd)}')
        return proc.returncode, (b''.join(chunks).decode('utf-8') if capture else None)


class TextTarIOWrap:
    class TextTarIoIter:
        def __init__(self, iter: Iterator[bytes]): self._iter = iter
        def __next__(self): return next(self._iter).decode('utf-8')
    def __init__(self, io: IO[bytes]): self._io = io
    def __iter__(self): return TextTarIOWrap.TextTarIoIter(iter(self._io))

class PacmanError(Exception): pass
class PacmanInstallError(PacmanError): pass
class PacmanListError(PacmanError): pass
class PacmanInfoError(PacmanError): pass

class BaseCategories:
    def __init__(self):
        self.include: list[str] = []
        self.source: list[str] = []
        self.library: list[str] = []
        self.binary: list[str] = []
        self.other: list[str] = []
class FileCategories(BaseCategories): pass
class DirCategories(BaseCategories): pass
class PacmanPackageInfo:
    def __init__(self, name: str, version: str, dbDir: str, files: list[str]):
        self.name = name
        self.version = version
        self.dbDir = dbDir
        self.files, self.dirs, self.configs = self._parseFiles(files)
    
    def _parseFiles(self, files: list[str]) -> tuple[FileCategories, DirCategories, list[str]]:
        fileCats, dirCats = FileCategories(), DirCategories()
        configs = []
        def assignCat(cats: BaseCategories, pComps, f):
            added = False
            for pc in reversed(pComps):
                if pc in ('include', 'includes', 'inc', 'Include', 'Includes', 'Inc', 'INCLUDE', 'INCLUDES', 'INC'):
                    added = True
                    cats.include.append(f)
                elif pc in ('src', 'source', 'sources', 'Src', 'Source', 'Sources', 'SRC', 'SOURCE', 'SOURCES'):
                    added = True
                    cats.source.append(f)
                elif pc in ('lib', 'library', 'libraries', 'Lib', 'Library', 'Libraries', 'LIB', 'LIBRARY', 'LIBRARIES'):
                    added = True
                    cats.library.append(f)
                elif pc in ('bin', 'binary', 'binaries', 'Bin', 'Binary', 'Binaries', 'BIN', 'BINARY', 'BINARIES'):
                    added = True
                    cats.binary.append(f)
                if added: break
            if not added: cats.other.append(f)
        for f in files:
            if os.path.isdir(f): assignCat(dirCats, f.split('/'), f)
            else:
                if f.endswith('.pc'): configs.append(f)
                assignCat(fileCats, f.split('/')[:-1], f)
        return fileCats, dirCats, configs

class Pacman(BaseTool):
    _localDbDirName = 'local'
    _syncDbDirName = 'sync'
    _descFileName = 'desc'
    _descNameKey = '%NAME%'
    _descVersionKey = '%VERSION%'
    _filesFileName = 'files'
    _filesFilesKey = '%FILES%'
    _cacheFileName = '.cache.msys2.pacman'
    def __init__(self, executable: str, dbPath: str, logPath: str, root: str):
        super().__init__(executable)
        self._dbPath: str = dbPath
        self._localDb: str = os.path.join(dbPath, Pacman._localDbDirName)
        self._syncDb: str = os.path.join(dbPath, Pacman._syncDbDirName)
        self._logPath: str = logPath
        self._root = root
        self._prefix = None
        self._prefixLen = 0
        self._available = []
        self._installed = []
        self._cacheFile = os.path.join(PATH, Pacman._cacheFileName)
        self.load()
    
    @staticmethod
    def _readPkgDesc(desc: Iterable[str]) -> tuple[str, str]:
        nlType, readCnt = 0, 0
        for line in desc:
            if nlType == 0:
                if line.startswith(Pacman._descNameKey): nlType = 1
                elif line.startswith(Pacman._descVersionKey): nlType = 2
            elif nlType == 1:
                name = line.strip()
                readCnt += 1
                nlType = 0
            elif nlType == 2:
                version = line.strip()
                readCnt += 1
                nlType = 0
            if readCnt >= 2: break
        return name, version
    @staticmethod
    def _mpReadPkgDesc(pkgDbDir: str) -> tuple[str, str, str]:
        print('---- _mpReadPkgDesc')
        descFile = os.path.join(pkgDbDir, Pacman._descFileName)
        if not os.path.exists(descFile): raise ValueError(f'No description file ("{Pacman._descFileName}") for package "{pkgDbDir}"')
        with open(descFile, 'r') as f:
            return *Pacman._readPkgDesc(f), pkgDbDir
    
    @staticmethod
    def _readPkgFiles(root: str, pkgDbDir: str) -> list[str]:
        filesFile = os.path.join(pkgDbDir, Pacman._filesFileName)
        if not os.path.exists(filesFile): raise ValueError(f'No description file ("{Pacman._filesFileName}") for package "{pkgDbDir}"')
        with open(filesFile, 'r') as f:
            lines = f.readlines()
            start = 0
            while not lines[start].startswith(Pacman._filesFilesKey): start += 1
            files = []
            for line in (str.strip, lines[start + 1:]):
                if len(line) <= 0: break # end of section
                files.append(root + line)
        return files

    def _getStateStr(self):
        return \
            f'{MSYS_MODE}' \
            f'{self._executable}' \
            f'{self._dbPath}' \
            f'{self._localDb}' \
            f'{self._syncDb}' \
            f'{self._logPath}' \
            f'{self._root}'

    def load(self):
        start = time.perf_counter()

        if os.path.exists(self._cacheFile):
            if os.path.exists(self._logPath) and os.path.getmtime(self._logPath) > os.path.getmtime(self._cacheFile):
                os.remove(self._cacheFile)
            else:
                try:
                    cache = cacheLoad(self._cacheFile)
                    if self._getStateStr() != cache['state']:
                        os.remove(self._cacheFile)
                    else:
                        self._available = cache['available']
                        self._installed = cache['installed']
                        self._prefix = cache['prefix']
                        self._prefixLen = len(self._prefix)

                        end = time.perf_counter()
                        print(f'Loaded pacman package cache in {"%0.3f" % (end - start)} seconds')

                        return # Valid cache
                except CacheLoadError:
                    os.remove(self._cacheFile)

        # Invalid cahce
        syncFile = os.path.join(self._syncDb, f'{MSYS_MODE.lower()}.db')
        try:
            if not os.path.exists(syncFile):
                self.run('-Sy', check=True)
                assert os.path.exists(syncFile)
        except BaseException: raise PacmanListError(f'Unable to locate sync db file "{syncFile}"')

        names = []
        try:
            with zstandard.open(syncFile, 'rb') as zstd:
                zstd: zstandard.ZstdDecompressionReader
                with tarfile.open(fileobj=zstd, mode='r|') as tar:
                    for descItem in filter(lambda i: i.isfile() and i.name.endswith(Pacman._descFileName), tar):
                        name, ver = Pacman._readPkgDesc(TextTarIOWrap(tar.extractfile(descItem)))
                        names.append(name)
                        self._available.append((name, ver))
        except BaseException as ex:
            raise PacmanListError(f'Unable to collect available packages: {ex}')

        self._prefix = os.path.commonprefix(names)
        self._prefixLen = len(self._prefix)
        self._available = list(map(lambda a: (a[0][self._prefixLen:], a[1]), self._available))

        try:
            from mincomp.core.workers import WorkerExecutor
            with WorkerExecutor(2) as executor:
                futures = [
                    executor.submit('__mpReadPkgDesc', pkgDbDir) for pkgDbDir in filter(
                        lambda f: os.path.isdir(f),
                        map(
                            lambda f: os.path.join(self._localDb, f),
                            os.listdir(self._localDb)
                        )
                )]
                for future in as_completed(futures):
                    name, ver, pDir = future.result()
                    if not name.startswith(self._prefix): continue
                    self._installed.append((name[self._prefixLen:], ver, pDir))
        except BaseException as ex:
            raise PacmanListError(f'Unable to collect installed packages: {ex}')
        
        cacheStore({
            'state': self._getStateStr(),
            'available': self._available,
            'installed': self._installed,
            'prefix': self._prefix
        }, self._cacheFile)

        end = time.perf_counter()
        print(f'Loaded pacman package status in {"%0.3f" % (end - start)} seconds')
    
    def getAvailable(self) -> list[str]: return list(map(lambda pv: pv[0], self._available))
    def getInstalled(self) -> list[str]: return list(map(lambda pvd: pvd[0], self._installed))
    
    def install(self, pkg: str | Iterable[str]) -> None:
        toInstall = []
        for p in (pkg,) if isinstance(pkg, str) else pkg:
            p = p if not p.startswith(self._prefix) else p[self._prefixLen:]
            if any(map(lambda pvd: pvd[0] == p, self._installed)): pass
            elif any(map(lambda pv: pv[0] == p, self._available)): toInstall.append(f'{self._prefix}{p}')
            else: raise PacmanInstallError(f'Unknown package "{p}", not found among installed, nor available')
        if len(toInstall) > 0:
            print('Installing msys2 pacman packages:', *map(lambda i: f'  {i}', toInstall), sep='\n')
            rCode, _ = self.run(['-Sy', '--noconfirm', *toInstall])
            if rCode != 0:
                raise PacmanInstallError(f'Could not install one or more packages')

    def getInfo(self, pkg: str) -> PacmanPackageInfo:
        pFullName = pkg if pkg.startswith(self._prefix) else f'{self._prefix}{pkg}'
        pkgEntry = next(filter(lambda pvd: pvd[0] == pFullName, self._installed), None)
        if pkgEntry is None: raise PacmanInfoError(f'Package "{pkg}" is not installed')
        try:
            files = Pacman._readPkgFiles(self._root, pkgEntry[2])
        except BaseException as ex:
            raise PacmanInfoError(f'Error obtaining package "{pkg}" information: {ex}')
        return PacmanPackageInfo(*pkgEntry, files)


class PkgConfError(Exception): pass
class PkgConfListError(PkgConfError): pass
class PkgConfInfoError(PkgConfError): pass

class PkgConfInfo:
    def __init__(self, cFlags: list[str], lFlags: list[str]):
        self.cFlags = cFlags
        self.lFlags = lFlags

class PkgConf(BaseTool):
    def __init__(self, executable: str):
        super().__init__(executable)
        self._configs = []
        self.load()
    
    def load(self):
        start = time.perf_counter()

        try:
            _, stdout = self.run(['--list-all'], capture=True, check=True)
            for line in stdout.splitlines():
                spacePos = line.find(' ')
                if spacePos == -1: continue
                self._configs.append(line[:spacePos])
        except BaseException as ex:
            raise PkgConfListError(f'Unable to obtain package config list: {ex}')

        end = time.perf_counter()
        print(f'Loaded pkgconf configs in {"%0.3f" % (end - start)} seconds')
    
    def getConfigs(self) -> list[str]:
        return self._configs.copy()
    
    def getInfo(self, pkg: str) -> PkgConfInfo:
        if pkg not in self._configs and not os.path.exists(pkg):
            raise PacmanInfoError(f'No configuration for "{pkg}" package or provided file does not exist')
        try:
            def getInfo(cmd):
                _, out = self.run(cmd, check=True)
                return out
            with ThreadPoolExecutor(2) as executor:
                fCFlags = executor.submit(getInfo, ['--cflags', pkg])
                fLFlags = executor.submit(getInfo, ['--libs', pkg])
                wait((fCFlags, fLFlags))
                cFlagsOut = fCFlags.result()
                LFlagsOut = fLFlags.result()
            def process(flags: list[str], out: str):
                quote, acc = None, None
                for flag in out.split(' '):
                    if acc != None:
                        if flag[-1] != quote: acc += flag
                        else:
                            flags.append(acc + flag)
                            quote, acc = None, None
                    elif flag[0] in ('\'', '"'):
                        quote, acc = flag[0], flag
                    else:
                        flags.append(flag)
                if acc != None:
                    raise ValueError('Flag output has unclosed tag: ""')
            cFlags, lFlags = [], []
            process(cFlags, cFlagsOut)
            process(lFlags, LFlagsOut)
            return PkgConfInfo(cFlags, lFlags)
        except BaseException as ex:
            raise PkgConfInfoError(f'Unable to obtain package information on "{pkg}": {ex}')


class Ntldd(BaseTool):
    def __init__(self, executable: str):
        super().__init__(executable)

    def list(self, path: str, searchPaths: Iterable[str]) -> list[tuple[str, str]]:
        searchFlags= []
        for sp in searchPaths: searchFlags.extend(['-D', os.path.abspath(sp)])
        _, out = self.run([*searchFlags, path], capture=True, check=True)
        mask = re.compile(r'^.*([ \t]+\([0-9a-fA-FxX]+\))[ \t]*$')
        result = []
        for line in out.splitlines():
            mapPos = line.find('=>')
            if mapPos != -1:
                name = line[:mapPos].strip()
                file = line[mapPos + 2:]
                match = mask.match(file)
                if match:
                    file = os.path.abspath(file[0:match.start(1)].strip())
                else:
                    file = os.path.abspath(file.strip())
            else:
                match = mask.match(line)
                if match:
                    name = os.path.abspath(line[0:match.start(1)].strip())
                else:
                    name = os.path.abspath(line.strip())
                file = os.path.abspath(name)
            result.append((name, file))
        return result


def setup():
    msys_root = os.path.join(PATH, MSYS_ROOT)
    if not os.path.exists(msys_root):
        msys_base_file = os.path.join(PATH, MSYS_BASE_FILE)
        if not os.path.exists(msys_base_file):
            download_file(MSYS_BASE_URL, msys_base_file)
        
        print('Decompressing install package ...')
        with zstandard.open(msys_base_file, 'rb') as zstd:
            print('Extracting archive ...')
            with tarfile.open(fileobj=zstd, mode='r|') as tar:
                tar.extractall(path=PATH)

def check_base():
    needed = ['llvm', 'clang', 'winpthreads', 'headers', 'tools', 'ntldd', 'pkgconf']
    getPacman().install(needed)

def detectBaseComponents():
    msys_root = os.path.join(PATH, MSYS_ROOT)
    if not os.path.exists(msys_root): raise ValueError('Cannot detect components: msys2 not detected')
    global bash_executable, cygpath_executable
    proc = run([os.path.join(msys_root, 'msys2_shell.cmd'), f'-{MSYS_MODE.lower()}', '-defterm', '-no-start', '-lc', 'cygpath -wm $(which bash)'], stdout=PIPE, stderr=STDOUT, stdin=DEVNULL, check=True, shell=True)
    bash_executable = os.path.abspath(proc.stdout.decode('utf-8').strip())

    proc = Popen([os.path.join(msys_root, 'msys2_shell.cmd'), f'-{MSYS_MODE.lower()}', '-defterm', '-no-start', '-l'], stdout=PIPE, stderr=STDOUT, stdin=PIPE, shell=True)
    proc.communicate('exit')
    if proc.wait() != 0:
        raise RuntimeError('Failed msys2 launch')

    cygpath_executable = which('cygpath')

    run([which('pacman'), '-Sy'], stdout=PIPE, stderr=STDOUT, stdin=DEVNULL, check=True)

def setBaseComponents():
    global bash_executable, cygpath_executable
    bash_executable = config['bash']
    cygpath_executable = config['cygpath']

def check_base_config(cfg_file: str):
    global config
    if config != None: return

    success, changes = True, False
    if not os.path.exists(cfg_file):
        success, changes = False, True
    else:
        try: config = cacheLoad(cfg_file)
        except CacheLoadError: success, changes = False, True
    if not success:
        detectBaseComponents()
        config = {'bash': bash_executable}
    else: setBaseComponents()
    
    if 'cygpath' not in config:
        changes = True
        config['cygpath'] = which('cygpath')
    if 'pacman' not in config:
        changes = True
        pacman = which('pacman')
        proc = run([pacman, '-Dv'], stdout=PIPE, stderr=STDOUT, stdin=DEVNULL, check=True)
        kvs = dict(map(
            lambda sl: (sl[0].strip(), sl[1].strip()),
            filter(
                lambda sl: len(sl) == 2,
                map(lambda line: line.split(':', 1), proc.stdout.decode('utf-8').splitlines())
            )
        ))
        config['pacman'] = {
            'path': pacman,
            'dbPath': winPath(kvs['DB Path']),
            'logPath': winPath(kvs['Log File']),
            'root': winPath(kvs['Root'])
        }
        if not config['pacman']['root'].endswith('/'): config['pacman']['root'] += '/'

    if changes: cacheStore(config, cfg_file)

def check_ext_config(cfg_file: str):
    changes = False
    if 'pkgconf' not in config:
        changes = True
        config['pkgconf'] = {
            'path': which('pkgconf'),
        }
    
    if 'ntldd' not in config:
        changes = True
        config['ntldd'] = {
            'path': which('ntldd'),
        }

    if changes: cacheStore(config, cfg_file)

__pacman = None
def getPacman():
    global __pacman
    if __pacman is None:
        __pacman = Pacman(
            config['pacman']['path'],
            config['pacman']['dbPath'],
            config['pacman']['logPath'],
            config['pacman']['root']
        )
    return __pacman

__pkgconf = None
def getPkgConf():
    global __pkgconf
    if __pkgconf is None:
        __pkgconf = PkgConf(
            config['pkgconf']['path']
        )
    return __pkgconf

__ntldd = None
def getNtldd():
    global __ntldd
    if __ntldd is None:
        __ntldd = Ntldd(
            config['ntldd']['path']
        )
    return __ntldd

__loaded = False
def loadMsys2():
    global __loaded
    if __loaded: return

    msys_root = os.path.join(PATH, MSYS_ROOT)
    if not os.path.exists(msys_root): setup()

    cfg_file = os.path.join(PATH, CONFIG_FILE)

    check_base_config(cfg_file)
    setBaseComponents()
    check_base()

    check_ext_config(cfg_file)

    __loaded = True
