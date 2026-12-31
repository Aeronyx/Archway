"""What Archway asks of the operating system, kept in one place.

Windows is the platform this was built and tested on. Elsewhere the functions
fall back to something plain, or report that they cannot tell.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import webbrowser
from typing import Iterable, Optional

IS_WINDOWS = sys.platform == "win32"
_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0          # CREATE_NO_WINDOW: helper commands must not flash a console
GAMECUBE_ADAPTER_ID = r"USB\VID_057E&PID_0337"
WINDOW_TITLE = "Archway"                              # the page's <title>, which an app window shows as its own


def _output(args: list[str], timeout: float = 15.0, env: Optional[dict] = None) -> str:
    try:
        done = subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=env,
                              encoding="utf-8", errors="replace",
                              stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
        return done.stdout or ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _powershell(script: str, values: Optional[dict] = None, timeout: float = 25.0) -> str:
    """Run a short PowerShell script and return what it wrote.

    Anything that comes from the player or a profile is handed over in environment
    variables, never pasted into the script, so no value can be read as code. The
    script writes its answer as UTF-8 bytes, whatever the console's code page is."""
    env = dict(os.environ)
    env.update({key: str(value) for key, value in (values or {}).items()})
    return _output(["powershell", "-NoProfile", "-NonInteractive", "-STA", "-Command", script], timeout, env)


_PS_WRITE = ("function Write-Utf8([string]$text) { $b = [Text.Encoding]::UTF8.GetBytes($text); "
             "$o = [Console]::OpenStandardOutput(); $o.Write($b, 0, $b.Length); $o.Flush() }; ")


def image_running(image: str) -> bool:
    """Is a program with this executable name running (any instance)?"""
    if IS_WINDOWS:
        return f'"{image.lower()}"' in _output(["tasklist", "/FI", f"IMAGENAME eq {image}", "/FO", "CSV", "/NH"]).lower()
    return bool(_output(["pgrep", "-x", os.path.splitext(image)[0]]).strip())


def programs() -> dict[int, str]:
    """Every running program: process id -> file name. Takes a few milliseconds. Windows only; {} elsewhere."""
    if not IS_WINDOWS:
        return {}
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):                     # PROCESSENTRY32W
        _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD),
                    ("heap", ctypes.c_size_t), ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
                    ("parent", wintypes.DWORD), ("priority", wintypes.LONG), ("flags", wintypes.DWORD),
                    ("name", wintypes.WCHAR * 260)]

    kernel = ctypes.WinDLL("kernel32")
    kernel.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.Process32FirstW.argtypes = kernel.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    snapshot = kernel.CreateToolhelp32Snapshot(2, 0)   # TH32CS_SNAPPROCESS
    if snapshot in (None, ctypes.c_void_p(-1).value):
        return {}
    found: dict[int, str] = {}
    try:
        entry = Entry(size=ctypes.sizeof(Entry))
        more = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            found[entry.pid] = entry.name
            more = kernel.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel.CloseHandle(snapshot)
    return found


def program_path(pid: int) -> str:
    """The full path of a running program, or "" if Windows does not tell."""
    if not IS_WINDOWS:
        return ""
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    process = kernel.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not process:
        return ""
    try:
        size = wintypes.DWORD(32768)
        path = ctypes.create_unicode_buffer(size.value)
        return path.value if kernel.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(size)) else ""
    finally:
        kernel.CloseHandle(process)


def window_open(title_prefix: str) -> bool:
    """Is a window open whose title starts with this text? Windows only; False elsewhere."""
    if not IS_WINDOWS or not title_prefix:
        return False
    out = _output(["tasklist", "/FI", f"WINDOWTITLE eq {title_prefix}*", "/FO", "CSV", "/NH"])
    return out.lstrip().startswith('"')


def gamecube_adapter_present() -> Optional[bool]:
    """Is the official GameCube controller adapter plugged in? None where that cannot be told."""
    if not IS_WINDOWS:
        return None
    script = ("if (Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue | "
              "Where-Object { $_.InstanceId -like '" + GAMECUBE_ADAPTER_ID + "*' }) { 'present' } else { 'absent' }")
    out = _powershell(script, timeout=25)
    if "present" in out:
        return True
    if "absent" in out:
        return False
    return None


def start(exe: str, args: Iterable[str] = (), cwd: str = "", path_prepend: Iterable[str] = ()) -> subprocess.Popen:
    """Start a program and leave it running on its own."""
    env = None
    extra = [p for p in path_prepend if p]
    if extra:
        env = dict(os.environ)
        env["PATH"] = os.pathsep.join([*extra, env.get("PATH", "")])
    return subprocess.Popen([exe, *args], cwd=cwd or None, env=env, close_fds=True,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if IS_WINDOWS else 0)


def open_url(url: str) -> None:
    """Hand a link such as steam://rungameid/... to whatever handles it."""
    if IS_WINDOWS:
        os.startfile(url)  # noqa: S606 - the link comes from a game profile
    else:
        webbrowser.open(url)


def open_folder(path: str) -> None:
    """Show a folder in the system's file manager."""
    if IS_WINDOWS:
        os.startfile(path)  # noqa: S606 - a folder Archway made itself
    else:
        webbrowser.open("file://" + path)


def copy_text(text: str) -> bool:
    """Put plain ASCII text, such as an address, on the clipboard. Windows only; False if it did not work.

    Done here rather than by the page: a browser only allows it while its window is in front,
    and by the time a sleeping room is awake the player may be somewhere else."""
    if not IS_WINDOWS or not text.isascii():
        return False
    clip = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "clip.exe")
    try:
        return subprocess.run([clip], input=text.encode("ascii"), timeout=5, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, creationflags=_NO_WINDOW).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def find_app_browser() -> Optional[str]:
    """A Chromium-family browser that can show a page as a plain app window."""
    candidates: list[str] = []
    if IS_WINDOWS:
        for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"),
                     os.environ.get("LOCALAPPDATA")):
            if base:
                candidates.append(os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"))
        for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"),
                     os.environ.get("LOCALAPPDATA")):
            if base:
                candidates.append(os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"))
    else:
        for name in ("microsoft-edge", "google-chrome", "chromium", "chromium-browser"):
            found = shutil.which(name)
            if found:
                candidates.append(found)
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def open_window(url: str, width: int = 980, height: int = 660) -> str:
    """Show the launcher page: as its own window when possible, else in the default browser.

    The size is only a first guess, and a browser that is already running ignores it; the
    page itself then puts the window where the player last left it. Returns "app" or "browser"."""
    browser = find_app_browser()
    if browser:
        try:
            mark = ("&" if "?" in url else "?") + "app=1"          # tells the page it has a window of its own
            subprocess.Popen([browser, f"--app={url}{mark}", f"--window-size={width},{height}"], close_fds=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return "app"
        except OSError:
            pass
    webbrowser.open(url)
    return "browser"


def raise_window(title: str = WINDOW_TITLE) -> bool:
    """Bring Archway's own app window to the front. True if one was found. Windows only."""
    if not IS_WINDOWS:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        for function in (user32.IsWindowVisible, user32.IsIconic, user32.SetForegroundWindow):
            function.argtypes = [wintypes.HWND]
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        found: list = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def visit(hwnd, _lparam):                      # type: ignore[no-untyped-def]
            if not user32.IsWindowVisible(hwnd):
                return True
            text = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, text, 256)
            if text.value != title:
                return True
            kind = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd, kind, 64)
            if kind.value.startswith("Chrome_WidgetWin"):   # an Edge or Chrome app window, not a folder of that name
                found.append(hwnd)
            return True

        user32.EnumWindows(visit, 0)
        if not found:
            return False
        if user32.IsIconic(found[0]):
            user32.ShowWindow(found[0], 9)             # SW_RESTORE
        user32.SetForegroundWindow(found[0])
        return True
    except Exception:
        return False


def alert(title: str, text: str) -> None:
    """A warning on top of everything, full-screen games included. Does not wait for the answer. Windows only."""
    if not IS_WINDOWS:
        return

    def show() -> None:
        import ctypes
        from ctypes import wintypes
        box = ctypes.WinDLL("user32").MessageBoxW
        box.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
        box(None, text, title, 0x30 | 0x10000 | 0x40000)   # MB_ICONWARNING, MB_SETFOREGROUND, MB_TOPMOST
    threading.Thread(target=show, name="alert", daemon=True).start()


# --------------------------------------------------------------------------- asking for a path
_PICK_SCRIPT = _PS_WRITE + r"""
Add-Type -AssemblyName System.Windows.Forms
[System.Windows.Forms.Application]::EnableVisualStyles()
# an invisible owner that is on top, so the dialog cannot open behind the launcher window
$owner = New-Object System.Windows.Forms.Form
$owner.TopMost = $true; $owner.ShowInTaskbar = $false; $owner.Opacity = 0
$owner.FormBorderStyle = 'None'; $owner.StartPosition = 'CenterScreen'; $owner.Width = 1; $owner.Height = 1
$owner.Show(); $owner.Activate()
if ($env:ARCHWAY_PICK_KIND -eq 'folder') {
  $d = New-Object System.Windows.Forms.FolderBrowserDialog
  $d.Description = $env:ARCHWAY_PICK_TITLE; $d.ShowNewFolderButton = $false
  if ($env:ARCHWAY_PICK_START) { $d.SelectedPath = $env:ARCHWAY_PICK_START }
  if ($d.ShowDialog($owner) -eq 'OK') { Write-Utf8 ('picked:' + $d.SelectedPath) } else { Write-Utf8 'cancelled' }
} else {
  $d = New-Object System.Windows.Forms.OpenFileDialog
  $d.Title = $env:ARCHWAY_PICK_TITLE; $d.CheckFileExists = $true
  $d.Filter = $env:ARCHWAY_PICK_FILTER
  if ($env:ARCHWAY_PICK_START) { $d.InitialDirectory = $env:ARCHWAY_PICK_START }
  if ($d.ShowDialog($owner) -eq 'OK') { Write-Utf8 ('picked:' + $d.FileName) } else { Write-Utf8 'cancelled' }
}
$owner.Close()
"""


def pick_path(kind: str = "file", title: str = "", start: str = "", pattern: str = "") -> Optional[str]:
    """Ask the player for a file or folder with the system's own dialog.

    Returns the chosen path, "" if they cancelled, or None where no dialog can be
    shown (the page then leaves the box to be typed in). pattern is a file-name
    pattern such as "*.exe" or "*.apsotn;*.apbp"."""
    kind = "folder" if kind == "folder" else "file"
    if start and not os.path.isdir(start):
        start = os.path.dirname(start)
    if start and not os.path.isdir(start):
        start = ""
    title = title or ("Choose a folder" if kind == "folder" else "Choose a file")
    if IS_WINDOWS:
        pattern = "".join(c for c in pattern if c.isalnum() or c in "*.;_- ")
        chosen = f"{pattern} ({pattern})|{pattern}|" if pattern else ""
        out = _powershell(_PICK_SCRIPT, {
            "ARCHWAY_PICK_KIND": kind, "ARCHWAY_PICK_TITLE": title, "ARCHWAY_PICK_START": start,
            "ARCHWAY_PICK_FILTER": chosen + "All files (*.*)|*.*"}, timeout=900)
        if out.startswith("picked:"):
            return out[len("picked:"):].strip()
        return "" if out.startswith("cancelled") else None
    try:                                               # elsewhere: Archipelago's own dialogs, when Archway runs inside it
        import Utils  # type: ignore
        if kind == "folder":
            return Utils.open_directory(title, start) or ""
        patterns = [p.strip().lstrip("*") for p in pattern.split(";") if p.strip()]
        return Utils.open_filename(title, [("Files", patterns or [""])], start) or ""
    except Exception:
        return None


# --------------------------------------------------------------------------- a shortcut to Archway itself
_SHORTCUT_SCRIPT = _PS_WRITE + r"""
$folder = $env:ARCHWAY_LNK_FOLDER
if (-not $folder) { $folder = [Environment]::GetFolderPath('Desktop') }
$path = Join-Path $folder ($env:ARCHWAY_LNK_NAME + '.lnk')
$link = (New-Object -ComObject WScript.Shell).CreateShortcut($path)
$link.TargetPath = $env:ARCHWAY_LNK_TARGET
$link.Arguments = $env:ARCHWAY_LNK_ARGS
$link.WorkingDirectory = $env:ARCHWAY_LNK_CWD
$link.Description = $env:ARCHWAY_LNK_ABOUT
if ($env:ARCHWAY_LNK_ICON) { $link.IconLocation = $env:ARCHWAY_LNK_ICON + ',0' }
$link.Save()
if (Test-Path -LiteralPath $path) { Write-Utf8 ('saved:' + $path) }
"""


def create_shortcut(name: str, target: str, arguments: Iterable[str] = (), working_dir: str = "", icon: str = "",
                    about: str = "", folder: str = "") -> str:
    """Make a shortcut (on the desktop unless a folder is given). Returns its path. Windows only."""
    if not IS_WINDOWS:
        raise OSError("shortcuts can only be made on Windows so far")
    out = _powershell(_SHORTCUT_SCRIPT, {
        "ARCHWAY_LNK_NAME": name, "ARCHWAY_LNK_TARGET": target,
        "ARCHWAY_LNK_ARGS": subprocess.list2cmdline(list(arguments)), "ARCHWAY_LNK_CWD": working_dir,
        "ARCHWAY_LNK_ICON": icon, "ARCHWAY_LNK_ABOUT": about, "ARCHWAY_LNK_FOLDER": folder})
    if not out.startswith("saved:"):
        raise OSError("Windows did not save the shortcut")
    return out[len("saved:"):].strip()
