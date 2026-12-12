import os
import shutil
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

from .common import Blocked


VSWHERE_PATH = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / (
    "Microsoft Visual Studio/Installer/vswhere.exe"
)

VS_ARCH_ALIASES = {
    True: ("amd64", "amd64"),
    "x64": ("amd64", "amd64"),
    "amd64": ("amd64", "amd64"),
    "x86": ("x86", "amd64"),
    "win32": ("x86", "amd64"),
    "arm64": ("arm64", "amd64"),
}


@lru_cache(maxsize=1)
def find_vs_installation():
    if os.name != "nt":
        return None
    if VSWHERE_PATH.is_file():
        for extra in (["-latest", "-products", "*", "-requires", "Microsoft.Component.MSBuild", "-property", "installationPath"],
                      ["-latest", "-prerelease", "-products", "*", "-property", "installationPath"]):
            try:
                result = subprocess.run([str(VSWHERE_PATH), *extra], capture_output=True, text=True,
                                        stdin=subprocess.DEVNULL, timeout=10, check=False)
            except (OSError, subprocess.TimeoutExpired):
                continue
            path = result.stdout.strip().splitlines()[0].strip() if result.stdout.strip() else ""
            if path and Path(path).is_dir():
                return Path(path)
    return None


@lru_cache(maxsize=4)
def vs_dev_environment(spec=True):
    if os.name != "nt":
        raise Blocked("Visual Studio developer environment is only available on Windows")
    if spec not in VS_ARCH_ALIASES:
        raise Blocked(f"Unsupported vs_dev_env architecture {spec!r}. Use true, x64, x86, or arm64")
    install = find_vs_installation()
    if not install:
        raise Blocked("Visual Studio installation not found via vswhere.exe")
    vsdevcmd = install / "Common7" / "Tools" / "VsDevCmd.bat"
    if not vsdevcmd.is_file():
        raise Blocked(f"VsDevCmd.bat not found under {install}")
    arch, host_arch = VS_ARCH_ALIASES[spec]
    command = f'cmd.exe /d /s /c ""{vsdevcmd}" -arch={arch} -host_arch={host_arch} -no_logo >nul && set"'
    try:
        result = subprocess.run(command, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Blocked(f"Could not initialize Visual Studio environment: {error}") from error
    if result.returncode:
        detail = (result.stderr.strip() or result.stdout.strip())[-800:]
        raise Blocked(f"VsDevCmd.bat exited {result.returncode}: {detail}".rstrip())
    values = {}
    for line in result.stdout.splitlines():
        name, sep, value = line.partition("=")
        if sep and name and not name.startswith("="):
            values[name] = value
    return values


def _first_existing(candidates):
    for candidate in candidates:
        if not candidate:
            continue
        path = Path(candidate)
        if path.is_file():
            return str(path)
    return None


@lru_cache(maxsize=1)
def discovered_tools():
    install = find_vs_installation()
    tools = {"python": sys.executable}
    if install:
        tools["vs_install"] = str(install)
    dotnet = shutil.which("dotnet") or _first_existing([
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "dotnet" / "dotnet.exe",
    ])
    if dotnet:
        tools["dotnet"] = dotnet
    msbuild = _first_existing([
        install / "MSBuild" / "Current" / "Bin" / "amd64" / "MSBuild.exe" if install else None,
        install / "MSBuild" / "Current" / "Bin" / "MSBuild.exe" if install else None,
        shutil.which("msbuild"),
    ])
    if msbuild:
        tools["msbuild"] = msbuild
    vstest = _first_existing([
        install / "Common7" / "IDE" / "CommonExtensions" / "Microsoft" / "TestWindow" / "vstest.console.exe" if install else None,
        shutil.which("vstest.console"),
    ])
    if vstest:
        tools["vstest"] = vstest
    cmake = _first_existing([
        shutil.which("cmake"),
        install / "Common7" / "IDE" / "CommonExtensions" / "Microsoft" / "CMake" / "CMake" / "bin" / "cmake.exe" if install else None,
    ])
    if cmake:
        tools["cmake"] = cmake
    ctest = _first_existing([
        shutil.which("ctest"),
        install / "Common7" / "IDE" / "CommonExtensions" / "Microsoft" / "CMake" / "CMake" / "bin" / "ctest.exe" if install else None,
    ])
    if ctest:
        tools["ctest"] = ctest
    ninja = _first_existing([
        shutil.which("ninja"),
        install / "Common7" / "IDE" / "CommonExtensions" / "Microsoft" / "CMake" / "Ninja" / "ninja.exe" if install else None,
    ])
    if ninja:
        tools["ninja"] = ninja
    return tools


def expand_check_argv(argv, *, build_dir=None, cache_dir=None, checkout=None):
    tokens = dict(discovered_tools())
    if build_dir is not None:
        tokens["build_dir"] = str(build_dir)
    if cache_dir is not None:
        tokens["cache_dir"] = str(cache_dir)
    if checkout is not None:
        tokens["checkout"] = str(checkout)
    expanded = []
    for argument in argv:
        value = argument
        for name, replacement in tokens.items():
            placeholder = "{" + name + "}"
            if placeholder in value:
                value = value.replace(placeholder, replacement)
        for known in ("dotnet", "msbuild", "vstest", "cmake", "ctest", "ninja", "vs_install"):
            placeholder = "{" + known + "}"
            if placeholder in value:
                raise Blocked(f"Required build tool {placeholder} was not found on this machine")
        expanded.append(value)
    return expanded
