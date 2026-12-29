"""What Archway.exe runs. Built by build_exe.py; from source, use  python -m archway  instead."""
import ssl  # noqa: F401 - loads the bundled OpenSSL before the search path below is put back
import sys

if sys.platform == "win32":
    # The packaged program points Windows at its own DLLs, and every program it starts would
    # inherit that: Archipelago and the games must find theirs, not ours.
    import ctypes
    ctypes.windll.kernel32.SetDllDirectoryW(None)

from archway.app import main  # noqa: E402

if __name__ == "__main__":
    main()
