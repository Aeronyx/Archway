"""Build dist/Archway.exe: Archway on its own, for players without Python. Windows only.

    pip install pyinstaller          (a virtual environment is best)
    python tools/build_exe.py [folder]      (default: dist)
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main() -> int:
    data = os.path.join(ROOT, "archway", "data")
    work = os.path.join(ROOT, "build", "exe")
    return subprocess.call([
        sys.executable, "-m", "PyInstaller", os.path.join(ROOT, "tools", "archway_exe.py"),
        "--name", "Archway", "--onefile", "--windowed", "--noconfirm", "--clean", "--noupx",
        "--icon", os.path.join(data, "icon.ico"), "--add-data", f"{data}{os.pathsep}archway/data",
        "--paths", ROOT, "--exclude-module", "tkinter",
        "--distpath", os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.join(ROOT, "dist"), "--workpath", work, "--specpath", work])


if __name__ == "__main__":
    sys.exit(main())
