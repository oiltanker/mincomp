import os
import sys
from types import ModuleType
import importlib.util

if sys.platform == 'win32':
    from .msys2 import build as build_interface
elif sys.platform == 'linux':
    raise NotImplementedError('Linux is not currently supported')
else:
    raise NotImplementedError(f'Platform "{sys.platform}" is not currently supported')

__all__ = [
    'fromFiles',
    'fromCode',
    'libFromFiles',
    'libFromCode'
]

def fromFiles(name: str, src: str | list[str], libs: list[str] | None = None, paths: dict[str, str] | None = None) -> ModuleType:
    """
    :param dict[str, str] paths:
        dictionary can contain ovrreides for:

        - **'build'**    path to contain build artifacts
        - **'install'**  path to contain installed artifacts
    """
    srcs = [src] if isinstance(src, str) else src
    statusArgs = ['module', name, srcs]
    if paths and 'install' in paths: statusArgs.append(paths['install'])
    moduleFile, upToDate = build_interface.getStatus(*statusArgs)

    if not upToDate:
        buildArgs = ['module', name, srcs]
        if libs: buildArgs.append(libs)
        if paths and 'build' in paths: buildArgs.append(paths['build'])

        installArgs = list(build_interface.build(*buildArgs))
        if paths and 'install' in paths: installArgs.append(paths['install'])
        moduleFile = build_interface.install(*installArgs)

    spec = importlib.util.spec_from_file_location(name, moduleFile)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load spec for {name} from {moduleFile}")

    if sys.platform == 'win32':
        os.add_dll_directory(os.path.dirname(moduleFile))
    module = importlib.util.module_from_spec(spec)
    sys.modules[f'mincomp.{name}'] = module
    spec.loader.exec_module(module)

    return module

def fromCode(name: str, code: str, libs: list[str] | None = None, paths: dict[str, str] | None = None) -> ModuleType:
    """
    :param dict[str, str] paths:
        dictionary can contain ovrreides for:

        - **'build'**    path to contain build artifacts
        - **'install'**  path to contain installed artifacts
    """
    tmp_src = os.path.join(paths['build'] if paths and 'build' in paths else build_interface.BUILD_DIR, f'__temp_{name}.cpp')
    if os.path.exists(tmp_src):
        outdated = False
        with open(tmp_src, 'r') as f:
            if f.read() != code: outdated = True
        if outdated: os.remove(tmp_src)
    else:
        with open(tmp_src, 'w') as f:
            f.write(tmp_src)

    return fromFiles(name, tmp_src, libs, paths)

def libFromFiles(name: str, src: str | list[str], libs: list[str] | None = None, paths: dict[str, str] | None = None) -> str:
    """
    :param dict[str, str] paths:
        dictionary can contain ovrreides for:

        - **'build'**    path to contain build artifacts
        - **'install'**  path to contain installed artifacts
    """
    buildArgs = ['library', name, [src] if isinstance(src, str) else src]
    if libs: buildArgs.append(libs)
    if paths and 'build' in paths: buildArgs.append(paths['build'])
    installArgs = list(build_interface.build(*buildArgs))
    if paths and 'install' in paths: installArgs.append(paths['install'])
    build_interface.install(*installArgs)
    return installArgs[0]

def libFromCode(name: str, code: str, libs: list[str] | None = None, paths: dict[str, str] | None = None) -> str:
    """
    :param dict[str, str] paths:
        dictionary can contain ovrreides for:

        - **'build'**    path to contain build artifacts
        - **'install'**  path to contain installed artifacts
    """
    tmp_src = os.path.join(paths['build'] if paths and 'build' in paths else build_interface.BUILD_DIR, f'__temp_{name}.cpp')
    if os.path.exists(tmp_src):
        outdated = False
        with open(tmp_src, 'r') as f:
            if f.read() != code: outdated = True
        if outdated: os.remove(tmp_src)
    else:
        with open(tmp_src, 'w') as f:
            f.write(tmp_src)

    return libFromFiles(name, tmp_src, libs, paths)