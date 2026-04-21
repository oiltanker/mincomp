from concurrent.futures import ThreadPoolExecutor, as_completed, wait
import os
import shutil
import sys
from sysconfig import get_paths, get_config_var
import sysconfig
from typing import Literal
from .core import *
from ..core.utils import *

PATH: str = os.path.abspath(os.path.dirname(__file__))
INSTALL_DIR: str = os.path.join(PATH, 'modules')
BUILD_DIR: str = os.path.join(PATH, 'build', get_config_var('SOABI'))

import cppy, nanobind
nb_includes = []
for root, dirs, files in os.walk(os.path.join(os.path.dirname(nanobind.include_dir()), 'ext')):
    for d in dirs:
        if d in ('include', 'Include', 'inc'):
            nb_includes.append(os.path.join(root, d).replace(os.sep, '/'))
moduleIncludes = list(map(lambda s: f'-I{s}', [
    cppy.get_include().replace(os.sep, '/'),
    nanobind.include_dir().replace(os.sep, '/'),
    nanobind.source_dir().replace(os.sep, '/'),
    *nb_includes
]))


lib_dirs = list(map(lambda p: f'-L{os.path.join(p, "libs").replace(os.sep, '/')}', filter(lambda p: os.path.exists(os.path.join(p, 'libs')), sys.path)))
lib_dirs.append(f'-L{os.path.abspath(os.path.curdir).replace(os.sep, '/')}')

paths = get_paths()
extra_compile_args = [
    '-fcolor-diagnostics',
    '-O3', '-DNDEBUG',
    f'-I{paths['include'].replace(os.sep, '/')}',
]
extra_compile_args += moduleIncludes

bin_file = os.path.join(sys.base_prefix, sysconfig.get_config_var('LDLIBRARY'))
python_lib = os.path.basename(bin_file)
python_lib = python_lib[:-len('.dll') if python_lib.endswith('.dll') else len(python_lib)]
extra_link_args = [
    f'-l{python_lib}',
]
extra_link_args += lib_dirs


def genLibFile(where = BUILD_DIR) -> None:
    localLib = f"lib{python_lib}.a"
    localLibPath = os.path.abspath(os.path.join(where, localLib))
    if not os.path.exists(localLibPath):
        print(f'Generating {localLib}')
        proc = runBash(['gendef', '-', bin_file.replace(os.sep, '/')], capture=True)
        if proc.returncode != 0 or proc.stdout.split(b'\n', 1)[0].find(b'failed') != -1:
            writeStdout(proc.stdout)
            raise RuntimeError('Unable to generate library definion')
        def_file = os.path.abspath(os.path.join(where, f'{python_lib}.def'))
        with open(def_file, 'wb') as f:
            f.write(proc.stdout.split(b'\n', 1)[1])
        runBash(['dlltool', '-D', bin_file.replace(os.sep, '/'), '-d', def_file.replace(os.sep, '/'), '-l', localLibPath.replace(os.sep, '/')], check=True)


def getOutNames(type: Literal['module', 'library', 'executable'], name: str) -> tuple[str, str | None]:
    outFileName = f'{name}{get_config_var("EXT_SUFFIX")}'
    outImpName = f'lib{outFileName[:-len(".pyd") if outFileName.endswith(".pyd") else len(outFileName)]}.a'
    if type == 'library':
        outFileName = f'{outFileName[:-len(".pyd") if outFileName.endswith(".pyd") else len(outFileName)]}.dll'
    elif type == 'executable':
        outFileName = f'{outFileName[:-len(".pyd") if outFileName.endswith(".pyd") else len(outFileName)]}.exe'
        outImpName = None
    return outFileName, outImpName

def getStandardFlag(standard: int) -> str:
    if standard == 17: return '-std=c++17'
    elif standard == 20: return '-std=c++20'
    elif standard == 23: return '-std=c++23'
    else:
        raise ValueError(f'C++ standard "{standard}" is not supported')

def deduceLibs(libs: list[str], where: str) -> tuple[list[str], list[str]]:
    pkgconf = getPkgConf()
    pacman = getPacman()
    configs = pkgconf.getConfigs()
    installed = pacman.getInstalled()
    available = pacman.getAvailable()

    cFlags, lFlags = set(), set()

    def addPacmanLib(lib: str):
        ppinf = pacman.getInfo(lib)
        if len(ppinf.configs) > 0:
            for pinf in map(lambda cFile: pkgconf.getInfo(cFile), ppinf.configs):
                cFlags.update(pinf.cFlags)
                lFlags.update(pinf.lFlags)
        else:
            for inc in ppinf.dirs.include: cFlags.add(f'-I{inc}')
            for lib in ppinf.dirs.library: lFlags.add(f'-L{lib}')
            for lib in ppinf.files.library:
                lfName = os.path.basename(lib)
                if lfName.startswith('lib'): lFlags.add(f'-l{lfName[len("lib"):]}')

    toInstall = []
    for lib in libs:
        if lib in configs:
            pinf = pkgconf.getInfo(lib)
            cFlags.update(pinf.cFlags)
            lFlags.update(pinf.lFlags)
        elif lib in installed:
            addPacmanLib(lib)
        elif os.path.exists(lib):
            lFlag = os.path.basename(lib)
            if not lFlag.startswith('lib'): raise ValueError(f'Cannot link regular file "{lib}"')
            lDir = os.path.dirname(os.path.abspath(lib))
            lFlags.add(f'-L{lDir.replace(os.sep, '/')}')
            lFlags.add(f'-l{lFlag[len("lib"):]}')
        elif lib in available:
            toInstall.append(lib)
        else:
            _, imp = getOutNames('module', lib)
            lFlags.add(f'-L{where.replace(os.sep, '/')}')
            lFlags.add(f'-l{imp[len("lib"):]}')
    
    pacman.install(toInstall)
    for lib in toInstall: addPacmanLib(lib)

    return list(cFlags), list(lFlags)

def collectDeps(path: str, linkFlags: list[str], where: str) -> list[str]:
    ntldd = getNtldd()
    searchPaths = [where.replace(os.sep, '/')]
    for lf in linkFlags:
        if lf.startswith('-L'): searchPaths.append(lf[len('-L'):])
    deps = ntldd.list(path, searchPaths)
    return list(map(lambda d: d[1], deps))

def getStatus(type: Literal['module', 'library', 'executable'], name: str, srcs: list[str], where = INSTALL_DIR) -> tuple[str, bool]:
    maxMTime = os.path.getmtime(srcs[0]) if len(srcs) > 0 else 0
    for s in srcs: maxMTime = max(maxMTime, os.path.getmtime(s))

    if type == 'module':
        nb_combined_src = os.path.join(nanobind.source_dir(), 'nb_combined.cpp')
        nb_mTime = os.path.getmtime(nb_combined_src)
        if maxMTime < nb_mTime: maxMTime = nb_mTime
    
    outFileName, outImpName = getOutNames(type, name)
    outDst = os.path.join(os.path.abspath(where), os.path.basename(outFileName))
    return outDst, os.path.exists(outDst) and os.path.getmtime(outDst) >= maxMTime

def build(type: Literal['module', 'library', 'executable'], name: str, srcs: list[str], libs: list[str] = [], standard: Literal[17, 20, 23] = 23, where = BUILD_DIR, verbose = False) -> tuple[str, list[str]]:
    loadMsys2()

    print(f'Building {name}')
    outFileName, outImpName = getOutNames(type, name)

    if not os.path.exists(where): os.makedirs(where)

    srcs = [s.replace(os.sep, '/') for s in srcs]
    maxMTime = os.path.getmtime(srcs[0]) if len(srcs) > 0 else 0
    sources, headers = [], []
    for s in srcs:
        maxMTime = max(maxMTime, os.path.getmtime(s))
        if not (s.endswith('.h') or s.endswith('.hpp')): sources.append(s)
        else: headers.append(s)
    includes = set(map(lambda h: os.path.dirname(h), headers))

    buildNB = None
    if type == 'module':
        nb_combined = os.path.join(where, 'nb_combined.o').replace(os.sep, '/')
        nb_combined_src = os.path.join(nanobind.source_dir(), 'nb_combined.cpp').replace(os.sep, '/')
        nb_mTime = os.path.getmtime(nb_combined_src)
        if not os.path.exists(nb_combined):
            buildNB = (nb_combined_src, nb_combined)
        elif maxMTime < nb_mTime:
            maxMTime = nb_mTime
            if nb_mTime > os.path.getmtime(nb_combined):
                buildNB = (nb_combined_src, nb_combined)

    def runBld(src, out):
        cmd = [
            'clang++', getStandardFlag(standard),
            src, '-c', '-o', out,
        ] + comp_flags + extra_compile_args + list(map(lambda i: f'-I{i}', includes))
        if verbose: cmd += '-v'
        proc = runBash(cmd, capture=True)
        stdout = b'\n>>>> ' + b' '.join(map(lambda c: str(c).encode('utf-8'), cmd)) + b'\n' + proc.stdout + b'\n'
        writeStdout(stdout)
        if proc.returncode != 0:
            raise RuntimeError(f'Failed running bash command: {" ".join(cmd)}')
        return os.path.getmtime(out), proc.returncode

    comp_flags, link_flags = deduceLibs(libs, where)
    if len(sources) > 1:
        oFiles = []
        toBuild = []
        for s in sources:
            oFile = os.path.abspath(os.path.join(where, '.'.join(os.path.basename(s).split('.')[:-1] + ['o']))).replace(os.sep, '/')
            oFiles.append(oFile)
            if os.path.exists(oFile):
                if os.path.getmtime(oFile) >= maxMTime: continue
            toBuild.append((os.path.abspath(s).replace(os.sep, '/'), oFile))
        if buildNB is not None:
            toBuild.append(buildNB)
        with ThreadPoolExecutor(os.cpu_count()) as executor:
            futures = [executor.submit(runBld, *tb) for tb in toBuild]
            for future in as_completed(futures):
                mTime, rCode = future.result()
                assert rCode == 0
                maxMTime = max(maxMTime, mTime)
        sources = oFiles
    elif buildNB is not None:
        runBld(*buildNB)
    
    if type == 'module':
        sources.append(nb_combined)
        genLibFile(where)
        link_flags.append(f'-L{where.replace(os.sep, '/')}')

    link_flags.append('-shared')
    outFilePath = os.path.abspath(os.path.join(where, outFileName)).replace(os.sep, '/')
    outImpPath = os.path.abspath(os.path.join(where, outImpName)).replace(os.sep, '/') if outImpName is not None else None
    if not os.path.exists(outFilePath) or os.path.getmtime(outFilePath) < maxMTime:
        cmd = [
            'clang++', getStandardFlag(standard),
            *sources,
            '-o', outFilePath,
        ] + list(map(lambda i: f'-I{i}', includes)) + extra_compile_args + \
            link_flags + extra_link_args
        if outImpPath is not None: cmd.append(f'-Wl,--out-implib,{outImpPath}')
        if verbose: cmd.append('-v')
        proc = runBash(cmd, capture=True)
        writeStdout(b'\n>>>> ' + b' '.join(map(lambda c: str(c).encode('utf-8'), cmd)) + b'\n' + proc.stdout + b'\n')
        if proc.returncode != 0:
            raise RuntimeError(f'Failed running bash command: {" ".join(cmd)}')
    print(f'Built module: {outFileName}')

    deps = collectDeps(outFilePath, link_flags + extra_link_args, where)
    return outFilePath, deps


def install(outFile: str, deps: list[str], where = INSTALL_DIR) -> str:
    path = os.path.abspath(where).replace(os.sep, '/')
    if not os.path.exists(path): os.makedirs(path)
    mixedPath = path.replace(os.sep, '/')
    mixedRoot = PATH.replace(os.sep, '/')

    outDst = os.path.join(path, os.path.basename(outFile)).replace(os.sep, '/')
    if os.path.exists(outDst) and os.path.getmtime(outDst) >= os.path.getmtime(outFile):
        print(f'skipping {outFile} - up to date')
    else:
        print(f'installing {outFile} -> {outDst}')
        shutil.copy(outFile, outDst)

    for file in deps:
        mixedFile = file.replace(os.sep, '/')
        if not (
            mixedFile.startswith(mixedRoot) or
            mixedFile.startswith(mixedPath)
        ): continue
        dst = os.path.join(path, os.path.basename(file)).replace(os.sep, '/')
        if os.path.exists(dst) and os.path.getmtime(dst) >= os.path.getmtime(file):
            print(f'skipping {file} - up to date')
            continue
        print(f'installing {file} -> {dst}')
        shutil.copy(file, dst)
    return outDst


def genClangd(standard: Literal[17, 20, 23] = 23, where = PATH) -> None:
    loadMsys2()

    cFlags = extra_compile_args + extra_link_args
    cFlags.append(getStandardFlag(standard))
    clangd_config = f"""
CompileFlags:
  Add: [\n    {',\n    '.join(map(lambda s: f"'{s.replace('\\', '\\\\')}'", cFlags))}\n  ]
  Compiler: "{which('clang++').replace('\\', '\\\\')}"

#Diagnostics:
#  ClangTidy:
"""

    clangdFile = os.path.join(where, ".clangd")
    with open(clangdFile, "w") as f:
        f.write(clangd_config)

    print(f"Generated .clangd ({clangdFile})")