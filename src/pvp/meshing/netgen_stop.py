"""Netgen's own stop flag (multithread.terminate), which its meshing loops
check: surface and volume meshing return within a fraction of a second once
it is set. The Python bindings don't expose it, but nglib exports
Ng_SetTerminate / Ng_UnSetTerminate, called here through ctypes on the
library netgen already loaded. The flag is process-wide and stays set until
cleared, so it is cleared before every meshing job."""
import ctypes
import os
import sys

_lib = None


def _nglib():
    """The nglib that netgen.libngpy uses, or None if netgen isn't loaded
    (nothing to stop then) or the library can't be found."""
    global _lib
    if _lib is not None:
        return _lib
    if "netgen.libngpy" not in sys.modules:
        return None
    try:
        if sys.platform.startswith("linux"):
            with open("/proc/self/maps") as maps:
                paths = {line.split()[-1] for line in maps if "libnglib" in line}
            path = next((p for p in paths if os.path.basename(p).startswith("libnglib")), None)
            if path is None:
                return None
            lib = ctypes.CDLL(path)          # already loaded: same handle
        elif sys.platform == "win32":
            import glob
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.GetModuleHandleW.restype = ctypes.c_void_p
            kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
            # the DLL's name and folder differ between builds: look next to
            # the netgen package and one level up, take the one that is loaded
            pkg = os.path.dirname(sys.modules["netgen.libngpy"].__file__)
            names = ["nglib.dll", "libnglib.dll"]
            for base in (pkg, os.path.dirname(pkg)):
                names += glob.glob(os.path.join(base, "*nglib*.dll"))
                names += glob.glob(os.path.join(base, "*", "*nglib*.dll"))
            name = next((n for n in names if kernel32.GetModuleHandleW(n)), None)
            if name is None:
                return None
            lib = ctypes.CDLL(name)
        else:
            return None
        lib.Ng_SetTerminate.restype = None
        lib.Ng_UnSetTerminate.restype = None
    except (OSError, AttributeError):
        return None
    _lib = lib
    return lib


def set_terminate(on: bool) -> bool:
    """Set (stop the running Netgen meshing) or clear the flag. Safe from any
    thread; False if netgen isn't loaded or the flag isn't reachable."""
    lib = _nglib()
    if lib is None:
        return False
    (lib.Ng_SetTerminate if on else lib.Ng_UnSetTerminate)()
    return True
