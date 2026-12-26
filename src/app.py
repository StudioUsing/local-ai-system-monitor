"""Local AI / System Monitor - always-on-top GPU, CPU and system stats, FPS, and local-AI tokens/s.

Drag to move. Right-click (or the tray icon) for options. Ctrl+Alt+G hides, Ctrl+Alt+T switches tabs.
"""
import calendar
import collections
import ctypes
import ctypes.wintypes
import json
import os
import queue
import re
import time
import types
import subprocess
import sys
import threading
import tkinter as tk
import tkinter.font as tkfont
import winreg

from gpu_any import NVIDIA, AnyGpu

APP_NAME = "Local AI / System Monitor"
APP_ID = "LocalAISystemMonitor"
APP_VERSION = "1.1.7"
DONATE_URL = "https://ko-fi.com/jeff829921"  # menu item / About button only appear when set
REPO = "StudioUsing/local-ai-system-monitor"   # GitHub repo: "Check for updates" (only when clicked)
FROZEN = getattr(sys, "frozen", False)  # True when running as the packaged .exe
BASE_DIR = os.path.dirname(sys.executable if FROZEN else os.path.abspath(__file__))
DATA_DIR = os.path.join(os.environ.get("LOCALAPPDATA", BASE_DIR), APP_ID)  # writable per-user folder
os.makedirs(DATA_DIR, exist_ok=True)

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = APP_ID


def startup_command():
    if FROZEN:
        return f'"{sys.executable}"'
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return f'"{pythonw}" "{os.path.abspath(__file__)}"'


def helper_command():
    """(program, arguments) for the admin helper (FPS + CPU temperature)."""
    data = f'--data "{DATA_DIR}"'  # so an admin running under another account still writes here
    if FROZEN:
        return os.path.join(BASE_DIR, f"{APP_ID}Helper.exe"), data
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return pythonw, f'"{os.path.join(BASE_DIR, "helper.py")}" {data}'


def helper_running():
    h = kernel32.OpenMutexW(0x00100000, False, f"Local\\{APP_ID}Helper")  # SYNCHRONIZE
    if h:
        kernel32.CloseHandle(h)
        return True
    return kernel32.GetLastError() == 5  # exists, owned by the (admin) helper


def start_helper():
    """Start the admin helper if it isn't running (Windows shows one UAC prompt)."""
    if not helper_running():
        prog, args = helper_command()
        if os.path.isfile(prog):
            ctypes.windll.shell32.ShellExecuteW(None, "runas", prog, args, BASE_DIR, 0)


def startup_enabled():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, RUN_NAME)
            return True
    except OSError:
        return False


def set_startup(enabled):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if enabled:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, startup_command())
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except OSError:
                pass

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

# Single instance: a second launch just exits.
_mutex = kernel32.CreateMutexW(None, False, f"Local\\{APP_ID}")
if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
    sys.exit(0)

class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_ulong), ("rcMonitor", ctypes.wintypes.RECT),
                ("rcWork", ctypes.wintypes.RECT), ("dwFlags", ctypes.c_ulong)]


user32.MonitorFromWindow.restype = ctypes.c_void_p
user32.MonitorFromWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MONITORINFO)]


def work_area(hwnd):
    """Work area (screen minus taskbar) of the monitor the window is on, or None."""
    mi = _MONITORINFO(cbSize=ctypes.sizeof(_MONITORINFO))
    mon = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
    return mi.rcWork if mon and user32.GetMonitorInfoW(mon, ctypes.byref(mi)) else None


MOD_ALT, MOD_CONTROL, MOD_NOREPEAT = 0x1, 0x2, 0x4000
WM_HOTKEY = 0x0312
HOTKEY_VK = ord("G")      # Ctrl+Alt+G: hide / show
HOTKEY_TAB_VK = ord("T")  # Ctrl+Alt+T: switch GPU / CPU tab
GWL_EXSTYLE, WS_EX_LAYERED, WS_EX_TRANSPARENT = -20, 0x80000, 0x20
OPACITY_LEVELS = (100, 85, 70, 50, 35)
DEFAULT_ALPHA = 0.85  # starting opacity (85%)

# Ollama's llama.cpp runner logs, per reply:  "|        eval time =  12830.53 ms /  1641 tokens (...)"
# and while generating, every ~3 s:           "n_gen =    379, tg = 125.96 t/s, tg_3s = 126.29 t/s"
EVAL_RE = re.compile(r"\|\s+eval time =\s*([\d.]+) ms /\s*(\d+) tokens")
LIVE_RE = re.compile(r"tg_3s = ([\d.]+) t/s")
TPS_HISTORY = 20      # average over the last 20 replies
TPS_MIN_TOKENS = 20   # ignore tiny replies (warm-ups, one-word answers)
TPS_BAR_MAX = 200.0   # bar is full at 200 tok/s

HIDDEN_KEY = "#010203"  # colour made fully transparent while hidden

TABS = ("System", "GPU", "CPU", "AI")  # "AI" is shown only when Ollama is installed
OLLAMA_URL = "http://127.0.0.1:11434"
PROMPT_RE = re.compile(r"prompt eval time =\s*([\d.]+) ms /\s*(\d+) tokens")
NCTX_RE = re.compile(r"n_ctx_slot = (\d+)")
CTX_USED_RE = re.compile(r"stop processing: n_tokens = (\d+)")
PROMPT_BAR_MAX = 3000.0  # prompt-reading bar is full at 3000 tok/s
# Total-power estimate: GPU + CPU + everything else (board, RAM, drives, fans, pump), then PSU losses.
OTHER_WATTS = 50.0
PSU_EFFICIENCY = 0.90
PSU_BAR_MAX = 850.0
DOWNLOAD_TURN_SECS = 30
RATE_EASING = 0.35  # share of each new network/disk reading taken per second (lower = steadier, slower to react)  # with several downloads, how long each one stays on the Downloads row
PARTIAL_EXTS = {".crdownload", ".part", ".partial", ".opdownload", ".download", ".!qb", ".!ut", ".tmp"}
VIRTUAL_NIC_RE = re.compile(r"(?i)loopback|isatap|teredo|virtual|vethernet|hyper-v|wan miniport|"
                            r"bluetooth|vmware|virtualbox|tap-|wintun|wireguard|npcap")

FPS_FILE = os.path.join(DATA_DIR, "fps.json")
FPS_BAR_MAX = 240.0
# Programs that draw frames but aren't games (never shown as FPS).
NON_GAMES = {
    "dwm.exe", "explorer.exe", "chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe",
    "msedgewebview2.exe", "code.exe", "pythonw.exe", "python.exe", "discord.exe", "steamwebhelper.exe",
    "steam.exe", "epicgameslauncher.exe", "epicwebhelper.exe", "shellexperiencehost.exe", "searchhost.exe",
    "startmenuexperiencehost.exe", "applicationframehost.exe", "textinputhost.exe", "widgetboard.exe",
    "nvidia overlay.exe", "nvidia app.exe", "systemsettings.exe", "windowsterminal.exe", "spotify.exe",
    "librehardwaremonitor.exe", "phoneexperiencehost.exe", "onscreen control.exe",
}

CONFIG = os.path.join(DATA_DIR, "config.json")

BG = "#2b2d31"
CARD = "#36383e"
FG = "#e6e6e6"
DIM = "#9a9a9a"
ACCENT = "#4a9eff"
WARN = "#f0b232"
HOT = "#f04747"
FONT = "Segoe UI"
EDGE_GAP = 30  # first-run gap from the top-right corner of the screen
SCALE_MIN, SCALE_MAX = 0.6, 2.5  # corner-grip size range
DEFAULT_SCALE = SCALE_MIN  # new installs start at the smallest size
DRAG_DEADZONE = 4  # pixels the mouse must move before a press becomes a window drag
SHORT_LABELS_BELOW = 0.9  # smaller than this, rows use their short labels so the larger text still fits


def text_scale(scale):
    """Text shrinks at a third of the rate of the widget, so it stays readable at small sizes."""
    return scale if scale >= 1 else 1 - (1 - scale) / 3

# Shared fonts, so the corner grip can resize every label at once (Tk re-lays out widgets using them).
_FONTS = {}
_font_scale = 1.0


def F(size, bold=False):
    key = (size, bold)
    if key not in _FONTS:
        _FONTS[key] = tkfont.Font(family=FONT, size=size, weight="bold" if bold else "normal")
        _size_font(key)
    return _FONTS[key]


def _size_font(key):
    size, bold = key
    # Small regular text (row labels, info lines) is already small at 100%: it never shrinks below that,
    # only grows. Bold text (values, tabs, title) follows the size.
    k = max(_font_scale, 1.0) if not bold and size <= 9 else _font_scale
    # 100%: the original point size; otherwise exact pixels, so steps between sizes are smooth.
    px = size if k == 1.0 else -max(1, round(size * k * _px_per_point()))
    if _FONTS[key].cget("size") != px:
        _FONTS[key].configure(size=px)


def _px_per_point():
    return tk._default_root.winfo_fpixels("1p") if tk._default_root else 96 / 72


def set_font_scale(scale):
    global _font_scale
    _font_scale = scale
    for key in _FONTS:
        _size_font(key)

QUERY = "name,power.draw,power.limit,utilization.gpu,temperature.gpu,memory.used,memory.total"
NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW


def load_config():
    try:
        with open(CONFIG, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_config(cfg):
    try:
        with open(CONFIG, "w", encoding="utf-8") as f:
            json.dump(cfg, f)
    except OSError:
        pass


def cpu_name():
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
            name = winreg.QueryValueEx(k, "ProcessorNameString")[0]
    except OSError:
        return "CPU"
    name = re.sub(r"\s+\d+-Core Processor|\(R\)|\(TM\)|CPU @.*|\s+Processor", "", name)
    return re.sub(r"^(AMD|Intel)\s+", "", name).strip() or "CPU"


class _PdhValue(ctypes.Structure):
    _fields_ = [("CStatus", ctypes.c_ulong), ("doubleValue", ctypes.c_double)]


class Pdh:
    """Minimal Windows performance-counter reader (no admin needed)."""
    FMT = 0x200 | 0x8000  # PDH_FMT_DOUBLE | PDH_FMT_NOCAP100

    def __init__(self, paths):
        self.pdh = ctypes.windll.pdh
        self.query = ctypes.c_void_p()
        self.pdh.PdhOpenQueryW(None, 0, ctypes.byref(self.query))
        self.counters = {}
        for key, path in paths.items():
            h = ctypes.c_void_p()
            if self.pdh.PdhAddEnglishCounterW(self.query, path, 0, ctypes.byref(h)) == 0:
                self.counters[key] = h
        self.pdh.PdhCollectQueryData(self.query)

    @staticmethod
    def expand(path):
        """Expand a wildcard counter path (e.g. Network Interface(*)) into one path per instance."""
        pdh = ctypes.windll.pdh
        size = ctypes.c_ulong(0)
        pdh.PdhExpandWildCardPathW(None, path, None, ctypes.byref(size), 0)
        if not size.value:
            return []
        buf = ctypes.create_unicode_buffer(size.value)
        if pdh.PdhExpandWildCardPathW(None, path, buf, ctypes.byref(size), 0) != 0:
            return []
        return [p for p in ctypes.wstring_at(ctypes.addressof(buf), size.value).split("\0") if p]

    def read(self):
        self.pdh.PdhCollectQueryData(self.query)
        out = {}
        for key, h in self.counters.items():
            v = _PdhValue()
            if self.pdh.PdhGetFormattedCounterValue(h, self.FMT, None, ctypes.byref(v)) == 0:
                out[key] = v.doubleValue
        return out


class _CoreTempShared(ctypes.Structure):
    """Layout of Core Temp's public shared memory ("CoreTempMappingObject")."""
    _fields_ = [("uiLoad", ctypes.c_uint * 256), ("uiTjMax", ctypes.c_uint * 128),
                ("uiCoreCnt", ctypes.c_uint), ("uiCPUCnt", ctypes.c_uint),
                ("fTemp", ctypes.c_float * 256), ("fVID", ctypes.c_float), ("fCPUSpeed", ctypes.c_float),
                ("fFSBSpeed", ctypes.c_float), ("fMultiplier", ctypes.c_float), ("sCPUName", ctypes.c_char * 100),
                ("ucFahrenheit", ctypes.c_ubyte), ("ucDeltaToTjMax", ctypes.c_ubyte)]


def coretemp_temp():
    """Hottest core temperature (°C) from Core Temp, if it is running; else None."""
    h = kernel32.OpenFileMappingW(0x0004, False, "CoreTempMappingObject")  # FILE_MAP_READ
    if not h:
        return None
    try:
        kernel32.MapViewOfFile.restype = ctypes.c_void_p
        view = kernel32.MapViewOfFile(h, 0x0004, 0, 0, ctypes.sizeof(_CoreTempShared))
        if not view:
            return None
        try:
            d = _CoreTempShared.from_buffer_copy(ctypes.string_at(view, ctypes.sizeof(_CoreTempShared)))
        finally:
            kernel32.UnmapViewOfFile(ctypes.c_void_p(view))
        n = max(1, min(256, d.uiCoreCnt * max(1, d.uiCPUCnt)))
        temps = []
        for i in range(n):
            t = d.fTemp[i]
            if d.ucDeltaToTjMax:
                t = d.uiTjMax[i // max(1, d.uiCoreCnt)] - t
            if d.ucFahrenheit:
                t = (t - 32) * 5 / 9
            temps.append(t)
        return max(temps) if temps else None
    finally:
        kernel32.CloseHandle(h)


def lhm_temp():
    """CPU temperature from LibreHardwareMonitor's web server (port 8085), if running; else None."""
    import urllib.request
    try:
        with urllib.request.urlopen("http://127.0.0.1:8085/data.json", timeout=1) as r:
            tree = json.loads(r.read())
    except (OSError, ValueError):
        return None
    found = []  # (sensor name, °C) under the CPU

    def walk(node, in_cpu):
        text = node.get("Text", "")
        in_cpu = in_cpu or bool(re.search(r"ryzen|intel|core i\d|core ultra|xeon|threadripper|epyc", text, re.I))
        m = re.match(r"\s*([\d.]+)\s*°C", node.get("Value", ""))
        if in_cpu and m:
            found.append((text, float(m.group(1))))
        for child in node.get("Children", []):
            walk(child, in_cpu)

    walk(tree, False)
    # The standard "CPU temperature": AMD Tctl/Tdie, else Intel package, else hottest core.
    for pattern in (r"tctl", r"package", r"core max", r"tdie"):
        for text, value in found:
            if re.search(pattern, text, re.I):
                return value
    return max((v for _, v in found), default=None)


class _MemStatus(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def ram_usage():
    """(used bytes, total bytes)."""
    m = _MemStatus()
    m.dwLength = ctypes.sizeof(m)
    if not kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
        return 0, 0
    return m.ullTotalPhys - m.ullAvailPhys, m.ullTotalPhys


def ram_speed():
    """Configured RAM speed in MT/s (e.g. 3600), from the hardware info; None if unknown."""
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-CimInstance Win32_PhysicalMemory | Measure-Object ConfiguredClockSpeed -Maximum).Maximum"],
            capture_output=True, text=True, timeout=20, creationflags=NO_WINDOW).stdout.strip()
        return int(out) if out.isdigit() and int(out) > 0 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def downloads_dir():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
            return os.path.expandvars(winreg.QueryValueEx(k, "{374DE290-123F-4565-9164-39C4925E467B}")[0])
    except OSError:
        return os.path.join(os.path.expanduser("~"), "Downloads")


def steam_libraries():
    """Every Steam library folder (main install plus any extra drives in libraryfolders.vdf)."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
            steam = os.path.normpath(winreg.QueryValueEx(k, "SteamPath")[0])
    except OSError:
        return []
    libs = [steam]
    try:
        with open(os.path.join(steam, "steamapps", "libraryfolders.vdf"), encoding="utf-8", errors="replace") as f:
            for m in re.finditer(r'"path"\s+"([^"]+)"', f.read()):
                p = os.path.normpath(m.group(1).replace("\\\\", "\\"))
                if p.lower() not in (x.lower() for x in libs):
                    libs.append(p)
    except OSError:
        pass
    return libs


def steam_downloads():
    """[(app id, game name or '')] for everything in a Steam library's 'downloading' folder."""
    found = []
    for lib in steam_libraries():
        apps = os.path.join(lib, "steamapps")
        try:
            ids = [e.name for e in os.scandir(os.path.join(apps, "downloading")) if e.is_dir()]
        except OSError:
            continue
        for app_id in ids:
            name = ""
            try:
                with open(os.path.join(apps, f"appmanifest_{app_id}.acf"), encoding="utf-8", errors="replace") as f:
                    m = re.search(r'"name"\s+"([^"]+)"', f.read())
                name = m.group(1) if m else ""
            except OSError:
                pass
            found.append((app_id, name))
    return found


STEAM_START_RE = re.compile(r"^\[([\d\- :]+)\] AppID (\d+) update started : download (\d+)/(\d+)")
STEAM_STATS_RE = re.compile(r"^\[([\d\- :]+)\] stats: \(Invalid, 0\) : (\d+) Bytes")


def log_time(stamp):
    try:
        return time.mktime(time.strptime(stamp, "%Y-%m-%d %H:%M:%S"))
    except ValueError:
        return time.time()


class SteamProgress:
    """Estimates how far a Steam download has got. Steam's content_log.txt records the download size
    when an update starts and the bytes received every ~5 minutes; live network speed fills the gaps."""

    def __init__(self):
        self.path, self.pos, self.rest = None, 0, ""
        self.starts = {}   # app id -> (log time, bytes already downloaded, bytes to download)
        self.stats = []    # (log time, bytes received in that interval), every app
        self.anchor, self.extra = None, 0.0

    def _read_log(self):
        if self.path is None:
            libs = steam_libraries()
            self.path = os.path.join(libs[0], "logs", "content_log.txt") if libs else ""
        try:
            size = os.path.getsize(self.path)
            if size < self.pos:  # Steam started a fresh log
                self.pos, self.rest = 0, ""
            if size == self.pos:
                return
            with open(self.path, "rb") as f:
                f.seek(self.pos)
                chunk = f.read()
        except OSError:
            return
        self.pos += len(chunk)
        lines, _, self.rest = (self.rest + chunk.decode("utf-8", "replace")).rpartition("\n")
        for line in lines.splitlines():
            m = STEAM_STATS_RE.match(line)
            if m:
                self.stats.append((m.group(1), int(m.group(2))))
                continue
            m = STEAM_START_RE.match(line)
            if m:
                self.starts[m.group(2)] = (m.group(1), int(m.group(3)), int(m.group(4)))

    def progress(self, app_ids, rx, dt):
        """(app id, fraction done) for the most recently started of app_ids, or (None, None)."""
        self._read_log()
        known = [a for a in app_ids if a in self.starts]
        if not known:
            return None, None
        app = max(known, key=lambda a: self.starts[a][0])
        started, done, total = self.starts[app]
        if total <= 0:
            return app, None
        after = [s for s in self.stats if s[0] > started]
        done += sum(b for _, b in after)
        last = after[-1][0] if after else started
        if last != self.anchor:  # new log entry: estimate what has arrived since it was written
            self.anchor = last
            self.extra = max(0.0, time.time() - log_time(last)) * rx
        else:
            self.extra += rx * dt
        return app, min(0.999, (done + self.extra) / total)


BNET_NAMES = {"wow": "World of Warcraft", "wow_classic": "WoW Classic", "wow_classic_era": "WoW Classic Era",
              "pro": "Overwatch 2", "fenris": "Diablo IV", "d3": "Diablo III", "osi": "Diablo II: Resurrected",
              "anbs": "Diablo Immortal", "hs_beta": "Hearthstone", "heroes": "Heroes of the Storm",
              "s1": "StarCraft", "s2": "StarCraft II", "w3": "Warcraft III", "gryphon": "Warcraft Rumble",
              "viper": "CoD: Black Ops 4", "odin": "CoD: Modern Warfare", "zeus": "CoD: Black Ops Cold War",
              "fore": "CoD: Vanguard", "auks": "Call of Duty", "rtro": "Blizzard Arcade Collection"}
BNET_FAMILY = {"wow": "World of Warcraft", "pro": "Overwatch", "diablo3": "Diablo III", "fenris": "Diablo IV",
               "hs": "Hearthstone", "s2": "StarCraft II", "callofduty": "Call of Duty"}


class LogTail:
    """Follows the newest Battle.net Agent log whose name starts with `prefix`, returning new whole lines."""

    def __init__(self, prefix, backlog):
        self.prefix, self.backlog = prefix, backlog  # backlog: bytes of history to read from a newly found log
        self.path, self.pos, self.rest, self.found_at = None, 0, "", -1e9
        self.changed_at = -1e9  # when the log last grew (monotonic)

    def lines(self):
        now = time.monotonic()
        if now - self.found_at > 30:  # the Agent starts new logs when it restarts or updates itself
            self.found_at = now
            root = os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"), "Battle.net", "Agent")
            logs = []
            try:
                for d in os.scandir(root):
                    if d.is_dir() and d.name.startswith("Agent."):
                        try:
                            logs += [e.path for e in os.scandir(os.path.join(d.path, "Logs"))
                                     if e.name.startswith(self.prefix) and e.name.endswith(".log")]
                        except OSError:
                            pass
            except OSError:
                pass
            newest = max(logs, key=os.path.getmtime) if logs else None
            if newest != self.path:
                self.path, self.rest = newest, ""
                try:
                    self.pos = max(0, os.path.getsize(newest) - self.backlog) if newest else 0
                except OSError:
                    self.pos = 0
        if not self.path:
            return []
        try:
            size = os.path.getsize(self.path)
            if size < self.pos:
                self.pos, self.rest = 0, ""
            if size == self.pos:
                return []
            with open(self.path, "rb") as f:
                f.seek(self.pos)
                chunk = f.read(2_000_000)
        except OSError:
            return []
        self.pos += len(chunk)
        self.changed_at = now
        lines, _, self.rest = (self.rest + chunk.decode("utf-8", "replace")).rpartition("\n")
        return lines.splitlines()


BNET_UPDATE_RE = re.compile(r"^\[\w (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)[^\]]*\] (\S+) Update Progress - ([\d.]+)")


class BattleNetProgress:
    """Battle.net installs/updates, from two Battle.net Agent logs:
    - AgentUpdate-*.log: a "<game> Update Progress - 0.2449" line every ~10 s while downloading. Small, so
      always there; the main source of % done.
    - Agent-*.log: every progress answer the Agent gives the launcher (~2 a second): exact speed, total size,
      and progress while "initializing". The Agent stops writing it at 8 MB (until it restarts), so it is
      only used while it is still growing."""

    def __init__(self):
        self.agent = LogTail("Agent-", 200_000)
        self.updates_log = LogTail("AgentUpdate-", 20_000)
        self.uid = None     # game the Agent-log lines being read belong to
        self.info = {}      # uid -> {"current", "total", "progress", "product_family", "paused", "download_rate"}
        self.seen = {}      # uid -> (recent (time, bytes) samples, when bytes last grew)
        self.updates = {}   # uid -> deque of (log time UTC, progress) from AgentUpdate, last ~2 minutes

    def _read_logs(self):
        for line in self.agent.lines():
            if line.startswith("["):  # a new log entry
                m = re.search(r"Request GET /install/(\S+)", line)
                self.uid = m.group(1) if m else None
                continue
            if self.uid is None:
                continue
            m = re.match(r'\s+"(current|total|progress|product_family|paused|download_rate)": "?([^",]+)', line)
            if m and (m.group(1) != "progress" or line.startswith('  "progress"')):  # top-level progress only
                self.info.setdefault(self.uid, {})[m.group(1)] = m.group(2)
        for line in self.updates_log.lines():
            m = BNET_UPDATE_RE.match(line)
            if m:
                t = calendar.timegm(time.strptime(m.group(1), "%Y-%m-%d %H:%M:%S"))
                hist = self.updates.setdefault(m.group(2), collections.deque())
                hist.append((t, float(m.group(3))))
                while len(hist) > 2 and t - hist[0][0] > 120:
                    hist.popleft()

    def _name(self, uid):
        if uid == "bna":
            return "Battle.net update"
        return BNET_NAMES.get(uid) or BNET_FAMILY.get(self.info.get(uid, {}).get("product_family", ""), "Battle.net")

    def downloads(self):
        """[(game name, speed, fraction done or None)] for Battle.net downloads that are moving.
        speed: bytes/sec, None if unknown, or a short label such as "setting up"."""
        self._read_logs()
        now, wall, found = time.monotonic(), time.time(), {}
        agent_live = now - self.agent.changed_at < 10
        # Main log (only while it is still being written): exact figures, and the "initializing" stage.
        for uid, d in (self.info.items() if agent_live else ()):
            try:
                current, total = int(d.get("current", 0)), int(d.get("total", 0))
                progress = float(d.get("progress", 0))
            except ValueError:
                continue
            samples, grew_at = self.seen.get(uid, (collections.deque(), 0.0))
            if samples and current < samples[-1][1]:  # a new stage started
                samples.clear()
            if samples and current > samples[-1][1]:
                grew_at = now
            samples.append((now, current))
            while len(samples) > 2 and now - samples[0][0] > 5:
                samples.popleft()
            self.seen[uid] = (samples, grew_at)
            span = now - samples[0][0]
            rate = (current - samples[0][1]) / span if span > 0 else 0.0
            if d.get("paused") == "true" or now - grew_at > 10:
                continue
            if progress > 0:  # downloading: overall progress, and Battle.net's own speed figure
                try:
                    rate = float(d.get("download_rate", 0)) or rate
                except ValueError:
                    pass
                found[uid] = (self._name(uid), rate, min(0.999, progress))
            else:  # still initializing: the bytes are that stage's work, not network traffic
                found[uid] = (self._name(uid), "setting up", min(0.999, current / total) if total else None)
        # Progress log: works however long the download runs.
        for uid, hist in self.updates.items():
            t, progress = hist[-1]
            if uid in found or progress >= 1.0 or wall - t > 90:  # covered above, finished, or paused/stopped
                continue
            rate = None
            try:
                total = int(self.info.get(uid, {}).get("total", 0))
            except ValueError:
                total = 0
            span = hist[-1][0] - hist[0][0]
            if total and span > 0:  # speed from how fast % done climbs
                rate = max(0.0, (hist[-1][1] - hist[0][1]) * total / span)
            found[uid] = (self._name(uid), rate, min(0.999, progress))
        return list(found.values())


def rate_text(bps):
    """Bytes/second as a short readable speed, always 3 digits (9.84 / 10.2 / 102) so the text
    keeps the same width as the number changes instead of jumping around."""
    for scale, unit in ((1e9, "GB/s"), (1e6, "MB/s"), (1e3, "KB/s")):
        if bps >= scale * 0.9995:  # 999.6 KB/s rounds to 1000, so show it as 1.00 MB/s
            v = bps / scale
            return f"{v:.2f} {unit}" if v < 9.995 else f"{v:.1f} {unit}" if v < 99.95 else f"{v:.0f} {unit}"
    return f"{max(0.0, bps) / 1e3:.2f} KB/s"


def ollama_installed():
    """True if the Ollama program is on this PC (PATH or its default install folder)."""
    import shutil
    if shutil.which("ollama"):
        return True
    local = os.environ.get("LOCALAPPDATA", "")
    return bool(local) and os.path.isfile(os.path.join(local, "Programs", "Ollama", "ollama.exe"))


def ollama_get(path, timeout=1.5):
    import urllib.request
    with urllib.request.urlopen(OLLAMA_URL + path, timeout=timeout) as r:
        return json.loads(r.read())


def ollama_settings():
    """The Ollama tuning variables people change most, from the user/system environment (registry)."""
    import winreg
    names = ("OLLAMA_CONTEXT_LENGTH", "OLLAMA_FLASH_ATTENTION", "OLLAMA_KV_CACHE_TYPE",
             "OLLAMA_MAX_LOADED_MODELS", "OLLAMA_KEEP_ALIVE")
    found = {}
    for root, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                      (winreg.HKEY_CURRENT_USER, "Environment")):  # user values win
        try:
            with winreg.OpenKey(root, key) as k:
                for n in names:
                    try:
                        found[n] = str(winreg.QueryValueEx(k, n)[0]).strip()
                    except OSError:
                        pass
        except OSError:
            pass
    return found


def settings_text(env):
    ctx = env.get("OLLAMA_CONTEXT_LENGTH")
    ctx = f"{int(ctx) // 1024}k" if ctx and ctx.isdigit() and int(ctx) >= 1024 else (ctx or "auto")
    fa = env.get("OLLAMA_FLASH_ATTENTION")
    fa = "auto" if fa is None else ("✓" if fa.lower() in ("1", "true", "yes", "on") else "off")
    return (f"ctx {ctx} · flash {fa} · KV {env.get('OLLAMA_KV_CACHE_TYPE') or 'f16'} · "
            f"max {env.get('OLLAMA_MAX_LOADED_MODELS') or 'auto'} · keep {env.get('OLLAMA_KEEP_ALIVE') or '5m'}")


def unloads_in(expires_at):
    """'unloads in 28 min' from Ollama's expires_at ('2026-12-09T16:35:32.6798318-05:00')."""
    import datetime
    try:
        txt = re.sub(r"\.\d+", "", expires_at)  # drop fractional seconds (Ollama sends 7 digits)
        left = (datetime.datetime.fromisoformat(txt) - datetime.datetime.now(datetime.timezone.utc)).total_seconds()
    except (TypeError, ValueError):
        return ""
    if left > 365 * 86400:
        return "stays loaded"
    if left <= 0:
        return "unloading"
    return f"unloads in {left / 60:.0f} min" if left >= 60 else f"unloads in {left:.0f} s"


def short_gb(nbytes):
    gb = nbytes / 2**30
    return f"{gb:.1f}" if gb < 100 else f"{gb:.0f}"


def level_color(fraction, warn=0.70, hot=0.90):
    if fraction >= hot:
        return HOT
    if fraction >= warn:
        return WARN
    return ACCENT


class Row:
    bar_h = 4    # bar thickness in pixels (grows with the widget size)
    all = []     # every Row, so a size change can resize their bars

    def __init__(self, parent, label, short=None):
        self.full_label, self.short_label = label, short or label
        self.frame = tk.Frame(parent, bg=BG)
        self.frame.pack(fill="x", padx=12, pady=(6, 0))
        top = self.top = tk.Frame(self.frame, bg=BG)
        top.pack(fill="x")
        self.label = tk.Label(top, text=label, bg=BG, fg=DIM, font=F(9))
        self.label.pack(side="left")
        self.value = tk.Label(top, text="--", bg=BG, fg=FG, font=F(10, True))
        self.value.pack(side="right")
        self.bar = tk.Canvas(self.frame, width=1, height=Row.bar_h, bg=CARD, highlightthickness=0, bd=0)
        self.bar.pack(fill="x", pady=(3, 0))
        Row.all.append(self)
        self.fill = self.bar.create_rectangle(0, 0, 0, 4, fill=ACCENT, width=0)
        self.fill2 = self.bar.create_rectangle(0, 0, 0, 4, fill=DIM, width=0)
        self.fraction = self.fraction2 = 0.0
        # Redraw when the bar gets its real width (e.g. switching to a tab that was hidden).
        self.bar.bind("<Configure>", lambda _e: self._draw(), add="+")

    def add_arrow(self, command, symbol="›", size=12):
        """A small clickable symbol at the right end (shown with show_arrow): › flips through several items.
        The click is bound later (App binds it after the window-wide drag handlers, which would replace it)."""
        self.arrow = tk.Label(self.top, text=symbol, bg=BG, fg=DIM, font=F(size, True), cursor="hand2", padx=4)
        self.arrow.bind("<Enter>", lambda _e: self.arrow.config(fg=FG))
        self.arrow.bind("<Leave>", lambda _e: self.arrow.config(fg=DIM))
        self.arrow_command, self.arrow_shown = command, False

    def show_arrow(self, show):
        if show != self.arrow_shown:
            self.arrow_shown = show
            if show:
                self.arrow.pack(side="right", before=self.value)
            else:
                self.arrow.pack_forget()

    def set(self, text, fraction, color, fraction2=0.0):
        """fraction2: optional grey segment drawn right after the coloured one."""
        self.value.config(text=text)
        self.fraction = max(0.0, min(1.0, fraction))
        self.fraction2 = max(0.0, min(1.0 - self.fraction, fraction2))
        self.bar.itemconfig(self.fill, fill=color)
        self._draw()

    def _draw(self):
        w = self.bar.winfo_width()
        h = Row.bar_h
        self.bar.coords(self.fill, 0, 0, w * self.fraction, h)
        self.bar.coords(self.fill2, w * self.fraction, 0, w * (self.fraction + self.fraction2), h)


class GpuWidget:
    def __init__(self):
        self.cfg = load_config()
        self.root = tk.Tk()
        self.root.title(APP_NAME)
        self.root.overrideredirect(True)
        self.root.configure(bg=BG)
        self.root.attributes("-topmost", self.cfg.get("topmost", True))
        self.root.attributes("-alpha", self.cfg.get("alpha", DEFAULT_ALPHA))
        if "x" in self.cfg and "y" in self.cfg:
            self.root.geometry(f"+{self.cfg['x']}+{self.cfg['y']}")
        self.locked = self.cfg.get("locked", True)  # locked = can't be dragged (padlock icon toggles it)

        # Full view: tab bar, then the GPU or CPU page.
        self.full = tk.Frame(self.root, bg=BG)
        # Width at 100%: what the bars' default 10 cm width plus margins always set, so 100% looks as before.
        self.base_w = round(self.root.winfo_fpixels("10c")) + 24
        self.width_spacer = tk.Frame(self.full, bg=BG, width=self.base_w, height=0)  # fixes widget width
        self.width_spacer.pack()
        # Title row: app name, with the padlock and ☰ on the right. Clickable even in click-through mode.
        self.titlebar = tk.Frame(self.full, bg=BG)
        self.titlebar.pack(fill="x", padx=12, pady=(6, 0))
        self.scale = 1.0
        self.logo = tk.Canvas(self.titlebar, bg=BG, highlightthickness=0, bd=0)
        self.draw_logo()
        self.logo.pack(side="left", padx=(0, 5))
        tk.Label(self.titlebar, text=APP_NAME, bg=BG, fg=DIM, font=F(8, True)).pack(side="left")
        tabbar = tk.Frame(self.full, bg=BG)
        tabbar.pack(fill="x", padx=12, pady=(4, 0))
        self.tabbar = tabbar
        self.passthrough = False  # True while clicks currently pass through the window
        self.tab_labels = {}
        for name in TABS:
            lbl = tk.Label(tabbar, text="A.I." if name == "AI" else name, bg=BG, fg=DIM, font=F(9, True), padx=6, pady=1,
                           cursor="hand2")
            lbl.pack(side="left", padx=(0, 4))
            self.tab_labels[name] = lbl  # click handler is added after the drag bindings (see below)
        # Settings button and padlock (top right). Inside the tab bar, so they stay clickable in click-through mode.
        self.menu_btn = tk.Label(self.titlebar, text="☰", bg=BG, fg=DIM, font=F(11), padx=6, cursor="hand2")
        self.menu_btn.pack(side="right")
        self.lock_btns = [self.make_lock_btn(self.titlebar)]
        self.lock_btns[0].pack(side="right", padx=(0, 2))
        # Shortcut hints, pinned to the bottom of the full view (pages pack above it).
        self.hint_label = tk.Label(self.full, text="Ctrl+Alt+T  switch tab   ·   Ctrl+Alt+G  hide", bg=BG, fg=DIM,
                                   font=F(8))
        self.hint_label.pack(side="bottom", pady=(0, 6))

        # GPU page
        self.gpu_page = tk.Frame(self.full, bg=BG)
        header = tk.Frame(self.gpu_page, bg=BG)
        header.pack(fill="x", padx=12, pady=(6, 0))
        self.title = tk.Label(header, text="GPU", bg=BG, fg=FG, font=F(10, True))
        self.title.pack(side="left")
        self.status = tk.Label(header, text="●", bg=BG, fg=DIM, font=F(8))
        self.status.pack(side="right")
        self.power = Row(self.gpu_page, "Power")
        self.usage = Row(self.gpu_page, "GPU usage")
        self.temp = Row(self.gpu_page, "Temperature")
        self.vram = Row(self.gpu_page, "Video memory", "VRAM")
        self.tps = Row(self.gpu_page, "Tokens/s (Ollama)", "Tokens/s")
        self.fps_row = Row(self.gpu_page, "FPS (game in front)", "FPS")
        self.fps_row.frame.pack_forget()  # shown only while a game is running in front
        self.fps_shown = False
        self.last_game_pid = None
        self.spacer = tk.Frame(self.gpu_page, bg=BG, height=10)
        self.spacer.pack()

        # CPU page
        self.cpu_page = tk.Frame(self.full, bg=BG)
        cheader = tk.Frame(self.cpu_page, bg=BG)
        cheader.pack(fill="x", padx=12, pady=(6, 0))
        tk.Label(cheader, text=cpu_name(), bg=BG, fg=FG, font=F(10, True)).pack(side="left")
        self.cpu_power = Row(self.cpu_page, "Power")
        self.cpu_usage = Row(self.cpu_page, "CPU usage")
        self.cpu_clock = Row(self.cpu_page, "Clock (average)", "Clock")
        self.cpu_temp = Row(self.cpu_page, "Temperature")
        tk.Frame(self.cpu_page, bg=BG, height=10).pack()
        self.cpu = {}          # filled by cpu_reader thread
        self.cpu_peak_w = 125.0

        # System page
        self.sys_page = tk.Frame(self.full, bg=BG)
        sheader = tk.Frame(self.sys_page, bg=BG)
        sheader.pack(fill="x", padx=12, pady=(6, 0))
        tk.Label(sheader, text="System", bg=BG, fg=FG, font=F(10, True)).pack(side="left")
        self.sys_power = Row(self.sys_page, "Total power (estimate, at wall)", "Total power")
        self.sys_ram = Row(self.sys_page, "RAM")
        self.sys_net = Row(self.sys_page, "Network")
        self.sys_disk = Row(self.sys_page, "Disk read / write", "Disk")
        # › flips All drives → C: → D: … ; the choice is remembered.
        self.sys_disk.add_arrow(self.next_disk)
        self.disk_choice = self.cfg.get("disk", "All")
        self.sys_dl = Row(self.sys_page, "Downloads")
        # Several downloads take turns on the row; the arrow (shown only then) skips to the next one.
        self.sys_dl.add_arrow(self.next_download)
        self.dl_index, self.dl_shown_at = 0, time.monotonic()
        self.arrow_rows = [self.sys_disk, self.sys_dl]
        tk.Frame(self.sys_page, bg=BG, height=10).pack()
        self.sys = {}          # filled by system_reader thread
        self.gpu_watts = None  # latest GPU draw, for the total-power estimate
        self.net_peak = 1e6    # bar scale (bytes/s), grows with the fastest speed seen
        self.disk_peak = 50e6

        # Local AI page (Ollama): loaded models, speeds, context, VRAM split, settings.
        self.ai_page = tk.Frame(self.full, bg=BG)
        aheader = tk.Frame(self.ai_page, bg=BG)
        aheader.pack(fill="x", padx=12, pady=(6, 0))
        self.ai_title = tk.Label(aheader, text="Ollama", bg=BG, fg=FG, font=F(10, True))
        self.ai_title.pack(side="left")
        self.ai_status = tk.Label(aheader, text="●", bg=BG, fg=DIM, font=F(8))
        self.ai_status.pack(side="right")
        self.ai_models_box = tk.Frame(self.ai_page, bg=BG)
        self.ai_models_box.pack(fill="x")
        self.ai_none = tk.Label(self.ai_models_box, text="No models loaded", bg=BG, fg=DIM, font=F(9))
        self.ai_none.pack(anchor="w", padx=12, pady=(6, 0))
        self.ai_model_rows = {}   # model name -> widgets
        self.ai_close_btns = []   # ✕ buttons; clickable even in click-through mode
        self.ai_gen = Row(self.ai_page, "Generating (tok/s)", "Generating")
        self.ai_prompt_row = Row(self.ai_page, "Reading prompt (last reply)", "Prompt")
        self.ai_ctx_row = Row(self.ai_page, "Context used (last reply)", "Context")
        self.ai_vram = Row(self.ai_page, "VRAM  AI · other", "VRAM")
        # ⏏ at the end: explains Clear VRAM and offers to do it (free the graphics card for a game).
        self.ai_vram.add_arrow(self.ask_clear_vram, symbol="⏏", size=10)
        self.ai_vram.show_arrow(True)
        self.arrow_rows.append(self.ai_vram)
        self.ai_settings = tk.Label(self.ai_page, text="", bg=BG, fg=DIM, font=F(8), anchor="w")
        self.ai_settings.pack(fill="x", padx=12, pady=(8, 0))
        tk.Frame(self.ai_page, bg=BG, height=10).pack()
        self.ai_ps = None          # /api/ps models list; None = Ollama not running
        self.ai_version = ""
        self.ai_env = {}
        self.ai_prompt = None      # (tokens, ms) of the last reply's prompt
        self.ai_ctx = None         # (tokens used, context size) of the last reply
        self.ai_nctx = None

        self.pages = {"System": self.sys_page, "GPU": self.gpu_page, "CPU": self.cpu_page, "AI": self.ai_page}
        self.tps_shown = True
        self.tps_hist = collections.deque(maxlen=TPS_HISTORY)  # (tokens, ms) of finished replies
        self.tps_live = None  # (tok/s, monotonic time) while a reply is being written
        self.ollama_checked = 0.0
        self.has_ollama = ollama_installed()
        self.show_tps_row(self.has_ollama)
        self.ai_tab_shown = True
        self.show_ai_tab(self.has_ollama)
        self.tab = self.cfg.get("tab", TABS[0])
        if self.tab not in self.visible_tabs():
            self.tab = TABS[0]
        self.set_tab(self.tab, save=False)

        # Resize grips (both bottom corners, shown only while unlocked): drag to make the whole widget bigger or
        # smaller, double-click for the default size. The right one keeps the left edge in place, the left one the right edge.
        self.grips = {}
        self.grip_places = {}
        self.resizing = self.reset_done = False
        for side, cursor, place in (("right", "size_nw_se", dict(relx=1.0, x=-2, anchor="se")),
                                    ("left", "size_ne_sw", dict(relx=0.0, x=2, anchor="sw"))):
            g = tk.Canvas(self.full, bg=BG, highlightthickness=0, bd=0, cursor=cursor)
            g.side, g.col = side, DIM
            self.grips[side] = g
            self.draw_grip(g)
            self.grip_places[side] = dict(rely=1.0, y=-2, **place)
        self.show_grips()

        # Compact view: one line.
        self.compact_view = tk.Frame(self.root, bg=BG)
        self.compact_label = tk.Label(self.compact_view, text="GPU --", bg=BG, fg=FG,
                                      font=F(10, True), padx=10, pady=5)
        self.compact_label.pack(side="left")
        # Padlock + settings button for compact mode; they stay clickable in click-through mode, like the tabs.
        self.compact_ctrl = tk.Frame(self.compact_view, bg=BG)
        self.compact_ctrl.pack(side="left")
        self.lock_btns.append(self.make_lock_btn(self.compact_ctrl))
        self.lock_btns[1].pack(side="left")
        self.compact_btn = tk.Label(self.compact_ctrl, text="☰", bg=BG, fg=DIM, font=F(11),
                                    padx=6, cursor="hand2")
        self.compact_btn.pack(side="left")

        # Hidden view: everything see-through except a small badge saying how to bring the monitor back.
        self.hidden_label = tk.Canvas(self.root, bg=HIDDEN_KEY, highlightthickness=0, bd=0)

        self.topmost = self.cfg.get("topmost", True)
        self.startup = startup_enabled()
        self.compact = self.cfg.get("compact", False)
        # On by default; the tab bar stays clickable (and right-clickable for the menu), so it can't get "lost".
        self.clickthrough = self.cfg.get("clickthrough", True)
        self.admin_features = self.cfg.get("admin_features", True)
        if self.admin_features:
            start_helper()
        (self.compact_view if self.compact else self.full).pack()
        self.menu = tk.Menu(self.root, tearoff=0)

        for w in self.all_widgets(self.root):
            w.bind("<ButtonPress-1>", self.start_drag)
            w.bind("<B1-Motion>", self.drag)
            w.bind("<ButtonRelease-1>", self.end_drag)
            w.bind("<Button-3>", self.show_menu)
        # Tabs: added with add="+" so they run alongside the drag handler instead of being replaced by it.
        for name, lbl in self.tab_labels.items():
            lbl.bind("<ButtonPress-1>", lambda _e, n=name: self.set_tab(n), add="+")
        self.menu_btn.bind("<ButtonRelease-1>", self.open_menu_from_button, add="+")
        for row in self.arrow_rows:
            row.arrow.bind("<ButtonRelease-1>", lambda _e, r=row: r.arrow_command(), add="+")
        # Using a tab or button while unlocked locks the widget again (not the padlock itself or the resize grips).
        for w in list(self.tab_labels.values()) + [self.menu_btn, self.compact_btn] + [r.arrow for r in self.arrow_rows]:
            w.bind("<ButtonPress-1>", self.auto_lock, add="+")
        self.menu_btn.bind("<Enter>", lambda _e: self.menu_btn.config(fg=FG, bg=CARD))
        self.menu_btn.bind("<Leave>", lambda _e: self.menu_btn.config(fg=DIM, bg=BG))
        self.compact_btn.bind("<ButtonRelease-1>", self.open_menu_from_button, add="+")
        self.compact_btn.bind("<Enter>", lambda _e: self.compact_btn.config(fg=FG, bg=CARD))
        self.compact_btn.bind("<Leave>", lambda _e: self.compact_btn.config(fg=DIM, bg=BG))
        # The grips replace the window-drag handlers they got above: dragging one resizes instead of moving.
        for g in self.grips.values():
            g.bind("<ButtonPress-1>", lambda e, g=g: self.start_resize(e, g))
            g.bind("<B1-Motion>", self.do_resize)
            g.bind("<ButtonRelease-1>", self.end_resize)
            g.bind("<Double-Button-1>", lambda _e, g=g: self.reset_size(g))
            g.bind("<Enter>", lambda _e, g=g: self.draw_grip(g, FG))
            g.bind("<Leave>", lambda _e, g=g: self.draw_grip(g, DIM))
        self.set_size(self.cfg.get("scale", DEFAULT_SCALE))
        for lb in self.lock_btns:
            lb.bind("<ButtonRelease-1>", lambda _e: self.toggle_lock(), add="+")
            lb.bind("<Enter>", lambda _e, c=lb: c.config(bg=CARD), add="+")
            lb.bind("<Leave>", lambda _e, c=lb: c.config(bg=BG), add="+")
        self.draw_locks()
        if "x" not in self.cfg or "y" not in self.cfg:  # first run: top-right corner of the main screen
            self.root.update_idletasks()
            self.root.geometry(f"+{self.root.winfo_screenwidth() - self.root.winfo_reqwidth() - EDGE_GAP}+{EDGE_GAP}")
            self._last_w = self.root.winfo_reqwidth()
        else:  # saved spot may be on a monitor that's gone: pull it back before the first paint
            self.root.update_idletasks()
            self.keep_on_screen()

        self.latest = None
        self.any_gpu = None  # AMD / Intel readings (AnyGpu.read), when there is no nvidia-smi
        self.error = None
        self.proc = None
        self.actions = queue.Queue()  # work handed to the Tk thread by other threads
        self.visible = True
        self.tray = self.make_tray()
        threading.Thread(target=self.reader, daemon=True).start()
        threading.Thread(target=self.hotkey_listener, daemon=True).start()
        threading.Thread(target=self.ollama_log_reader, daemon=True).start()
        threading.Thread(target=self.ollama_api_reader, daemon=True).start()
        threading.Thread(target=self.cpu_reader, daemon=True).start()
        threading.Thread(target=self.system_reader, daemon=True).start()
        self.root.after(300, self.refresh)
        self.root.after(100, self.poll_actions)
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    # --- menus (right-click and tray share the same items) --------------
    @staticmethod
    def box(on):
        return "☑" if on else "☐"

    def show_menu(self, e):
        m = self.menu
        m.delete(0, "end")
        m.add_command(label=f"{self.box(self.topmost)}  Always on top", command=self.toggle_topmost)
        m.add_command(label=f"{self.box(self.startup)}  Run at startup", command=self.toggle_startup)
        m.add_command(label=f"{self.box(self.compact)}  Compact mode", command=self.toggle_compact)
        m.add_command(label=f"{self.box(self.clickthrough)}  Click-through (tabs stay clickable)",
                      command=self.toggle_clickthrough)
        sub = tk.Menu(m, tearoff=0)
        for pct in OPACITY_LEVELS:
            mark = "●" if self.opacity_pct() == pct else "   "
            sub.add_command(label=f"{mark}  {pct}%", command=lambda p=pct: self.set_opacity(p))
        m.add_cascade(label="      Opacity", menu=sub)
        if ollama_installed():
            m.add_command(label="      Clear VRAM (unload Ollama models)", command=self.clear_vram)
        m.add_command(label=f"{self.box(self.admin_features)}  FPS & CPU temperature (asks for admin)",
                      command=self.toggle_admin_features)
        m.add_separator()
        if DONATE_URL:
            m.add_command(label="      ♥ Support this app", command=lambda: os.startfile(DONATE_URL))
        m.add_command(label="      Check for updates…", command=self.check_updates)
        m.add_command(label=f"      About / licenses  (v{APP_VERSION})", command=self.show_about)
        m.add_separator()
        m.add_command(label="      Close", command=self.close)
        m.tk_popup(e.x_root, e.y_root)

    def open_menu_from_button(self, e=None):
        """Open the settings menu just below whichever ☰ button was clicked."""
        b = self.compact_btn if self.compact else self.menu_btn
        pos = types.SimpleNamespace(x_root=b.winfo_rootx(), y_root=b.winfo_rooty() + b.winfo_height())
        self.show_menu(pos)

    def make_tray(self):
        try:
            import pystray
            from PIL import Image, ImageDraw
        except ImportError:
            return None
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((2, 2, 62, 62), radius=12, fill=BG)
        for i, h in enumerate((22, 36, 28, 46)):
            x = 10 + i * 12
            d.rectangle((x, 54 - h, x + 8, 54), fill=ACCENT)
        do = self.actions.put
        item = pystray.MenuItem
        menu = pystray.Menu(
            item("Show / Hide  (Ctrl+Alt+G)", lambda: do(self.toggle_visible), default=True),
            item("Switch tab  (Ctrl+Alt+T)", lambda: do(self.next_tab)),
            item(lambda _i: f"{self.box(self.topmost)}  Always on top", lambda: do(self.toggle_topmost)),
            item(lambda _i: f"{self.box(self.startup)}  Run at startup", lambda: do(self.toggle_startup)),
            item(lambda _i: f"{self.box(self.compact)}  Compact mode", lambda: do(self.toggle_compact)),
            item(lambda _i: f"{self.box(self.clickthrough)}  Click-through", lambda: do(self.toggle_clickthrough)),
            item("Opacity", pystray.Menu(*[
                item(lambda _i, p=pct: f"{'●' if self.opacity_pct() == p else '   '}  {p}%",
                     self.opacity_action(pct))
                for pct in OPACITY_LEVELS])),
            item("Clear VRAM (unload Ollama models)", lambda: self.clear_vram(),
                 visible=lambda _i: ollama_installed()),
            item(lambda _i: f"{self.box(self.admin_features)}  FPS & CPU temperature (asks for admin)",
                 lambda: do(self.toggle_admin_features)),
            pystray.Menu.SEPARATOR,
            item("♥ Support this app", lambda: os.startfile(DONATE_URL), visible=lambda _i: bool(DONATE_URL)),
            item("Check for updates…", lambda: do(self.check_updates)),
            item(f"About / licenses  (v{APP_VERSION})", lambda: do(self.show_about)),
            pystray.Menu.SEPARATOR,
            item("Close", lambda: do(self.close)),
        )
        icon = pystray.Icon(APP_ID, img, APP_NAME, menu)
        icon.run_detached()
        return icon

    def all_widgets(self, w):
        yield w
        for child in w.winfo_children():
            yield from self.all_widgets(child)

    # --- data -----------------------------------------------------------
    def reader(self):
        """Stream one line per second from a single long-lived nvidia-smi."""
        while True:
            try:
                self.proc = subprocess.Popen(
                    ["nvidia-smi", f"--query-gpu={QUERY}", "--format=csv,noheader,nounits", "-l", "1"],
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                    creationflags=NO_WINDOW)
                for line in self.proc.stdout:
                    parts = [p.strip() for p in line.split(",")]
                    if len(parts) == 7:
                        self.latest = parts
                        self.error = None
                self.proc.wait()
                if not self.latest:  # NVIDIA's driver is installed but reads no card (e.g. swapped for an AMD one)
                    self.any_gpu_reader(skip_nvidia=True)
            except OSError as e:
                self.error = str(e)
                self.any_gpu_reader()  # returns only if Windows lists no other GPU
            threading.Event().wait(3)

    def any_gpu_reader(self, skip_nvidia=False):
        """AMD / Intel graphics (no nvidia-smi): once a second from Windows' own counters."""
        gpu = AnyGpu()
        while True:
            threading.Event().wait(1)
            try:
                g = gpu.read()
            except (OSError, ValueError):
                g = None
            if g and skip_nvidia and g["vendor"] == NVIDIA:  # its driver is still starting: try nvidia-smi again
                g = None
            self.any_gpu = g
            if not g:
                return

    def refresh(self):
        cpu_line = self.update_cpu()
        sys_line = self.update_system()
        ai_line = self.update_ai()
        if self.tab == "CPU" and cpu_line:
            self.compact_label.config(text=cpu_line, fg=FG)
        elif self.tab == "System" and sys_line:
            self.compact_label.config(text=sys_line, fg=FG)
        elif self.tab == "AI" and ai_line:
            self.compact_label.config(text=ai_line, fg=FG)
        d = self.latest
        if d:
            try:
                name = d[0].replace("NVIDIA GeForce ", "")
                draw, limit = float(d[1]), float(d[2])
                util, temp = float(d[3]), float(d[4])
                used, total = float(d[5]), float(d[6])
                self.title.config(text=name)
                self.gpu_watts = draw
                self.power.set(f"{draw:.0f} W / {limit:.0f} W", draw / limit, level_color(draw / limit))
                self.usage.set(f"{util:.0f}%", util / 100, level_color(util / 100))
                self.temp.set(f"{temp:.0f} °C", temp / 90, level_color(temp, 70, 80))
                self.vram.set(f"{used / 1024:.1f} / {total / 1024:.0f} GB", used / total,
                              level_color(used / total, 0.85, 0.95))
                self.status.config(fg="#43b581")
                line = f"{draw:.0f} W · {util:.0f}% · {temp:.0f}°C · {used / 1024:.1f} GB"
                fps_text = self.update_fps()
                if fps_text:
                    line = fps_text + " · " + line
                tps_text = self.update_tps()
                if tps_text:
                    line += " · " + tps_text
                hottest = max(draw / limit, util / 100, (temp - 50) / 30 if temp > 50 else 0)
                if self.tab == "GPU" or (self.tab == "CPU" and not cpu_line) or (self.tab == "System" and not sys_line) \
                        or (self.tab == "AI" and not ai_line):
                    self.compact_label.config(text=line, fg=level_color(hottest) if hottest >= 0.7 else FG)
                if self.tray:
                    tip = f"{name}: {line}" + (f"\n{cpu_line}" if cpu_line else "") + (f"\n{sys_line}" if sys_line else "")
                    self.tray.title = tip[:127]  # Windows tooltip limit
            except (ValueError, ZeroDivisionError):
                self.status.config(fg=WARN)
        elif self.any_gpu:
            self.update_any_gpu(self.any_gpu, cpu_line, sys_line, ai_line)
        elif self.error and self.any_gpu_tried():  # nvidia-smi missing: no NVIDIA card (or driver). Everything else keeps working.
            self.show_no_nvidia()
            tps_text = self.update_tps()
            if self.tab == "GPU" or (self.tab == "CPU" and not cpu_line) or (self.tab == "System" and not sys_line) \
                    or (self.tab == "AI" and not ai_line):
                self.compact_label.config(text="No GPU stats" + (f" · {tps_text}" if tps_text else ""), fg=DIM)
        self.root.after(1000, self.refresh)

    def any_gpu_tried(self):
        """False for the first seconds without nvidia-smi, while the other way of reading is starting."""
        self.no_gpu_ticks = getattr(self, "no_gpu_ticks", 0) + 1
        return self.no_gpu_ticks > 5

    def update_any_gpu(self, g, cpu_line, sys_line, ai_line):
        """GPU tab on AMD / Intel graphics. Rows the card gives no reading for are left out."""
        if getattr(self, "no_nvidia_shown", False):  # the "no GPU" note was up (driver was restarting)
            self.no_nvidia_shown = False
            self.gpu_note.destroy()
            self.gpu_note = None
            self.any_rows = None
        temp = g["temp"] if g["temp"] is not None else g["chip_temp"]
        rows = tuple(row for row, shown in ((self.power, g["watts"] is not None), (self.usage, True),
                                            (self.temp, temp is not None), (self.vram, True)) if shown)
        if rows != getattr(self, "any_rows", None):
            self.any_rows = rows
            for row in (self.power, self.usage, self.temp, self.vram):
                row.frame.pack_forget()
            for row in rows:
                row.frame.pack(fill="x", padx=12, pady=(6, 0),
                               before=self.tps.frame if self.tps_shown else self.spacer)
        self.title.config(text=g["name"])
        self.status.config(fg="#43b581")
        util, used, total = g["util"], g["used"], g["total"] or 1
        parts = [f"{util:.0f}%"]
        self.usage.set(f"{util:.0f}%", util / 100, level_color(util / 100))
        self.gpu_watts = g["watts"]
        if g["watts"] is not None:
            self.gpu_peak_w = max(getattr(self, "gpu_peak_w", 100.0), g["watts"])
            self.power.set(f"{g['watts']:.0f} W", g["watts"] / self.gpu_peak_w, ACCENT)
            parts.insert(0, f"{g['watts']:.0f} W")
        if temp is not None:
            shared = " (whole chip)" if g["temp"] is None else ""
            self.temp.set(f"{temp:.0f} °C{shared}", temp / 90, level_color(temp, 75, 88))
            parts.append(f"{temp:.0f}°C")
        self.vram.set(f"{used / 2**30:.1f} / {total / 2**30:.0f} GB", used / total,
                      level_color(used / total, 0.85, 0.95))
        parts.append(f"{used / 2**30:.1f} GB")
        fps_text, tps_text = self.update_fps(), self.update_tps()
        line = " · ".join(x for x in (fps_text, *parts, tps_text) if x)
        if self.tab == "GPU" or (self.tab == "CPU" and not cpu_line) or (self.tab == "System" and not sys_line) \
                or (self.tab == "AI" and not ai_line):
            self.compact_label.config(text=line, fg=level_color(util / 100) if util >= 70 else FG)
        if self.tray:
            self.tray.title = "\n".join(x for x in (f"{g['name']}: {line}", cpu_line, sys_line) if x)[:127]

    def show_no_nvidia(self):
        """GPU tab when no graphics card can be read: a clear note instead of empty rows (once)."""
        if getattr(self, "no_nvidia_shown", False):
            return
        self.no_nvidia_shown = True
        self.title.config(text="No GPU found")
        self.status.config(fg=DIM)
        for row in (self.power, self.usage, self.temp, self.vram):
            row.frame.pack_forget()
        note = tk.Label(self.gpu_page, bg=BG, fg=DIM, font=F(9), justify="left", anchor="w",
                        wraplength=max(150, self.full.winfo_width() - 30),
                        text="Windows doesn't list a graphics card that can be read.\n\n"
                             "FPS, tokens/s and the other tabs still work.")
        note.pack(fill="x", padx=12, pady=(6, 0), before=self.tps.frame if self.tps_shown else self.spacer)
        self.bind_common(note)
        self.gpu_note = note

    # --- tabs ------------------------------------------------------------
    def visible_tabs(self):
        return [t for t in TABS if t != "AI" or self.has_ollama]

    def next_tab(self):
        tabs = self.visible_tabs()
        self.set_tab(tabs[(tabs.index(self.tab) + 1) % len(tabs)] if self.tab in tabs else tabs[0])

    def show_ai_tab(self, show):
        """The AI tab exists only while Ollama is installed."""
        if show and not self.ai_tab_shown:
            self.tab_labels["AI"].pack(side="left", padx=(0, 4), after=self.tab_labels["CPU"])
        elif not show and self.ai_tab_shown:
            self.tab_labels["AI"].pack_forget()
            if getattr(self, "tab", None) == "AI":
                self.set_tab(TABS[0])
        self.ai_tab_shown = show

    def set_tab(self, name, save=True):
        self.tab = name
        for n, lbl in self.tab_labels.items():
            lbl.config(fg=FG if n == name else DIM, bg=CARD if n == name else BG)
        for n, page in self.pages.items():
            if n != name:
                page.pack_forget()
        self.pages[name].pack(fill="x")
        if save:
            self.cfg["tab"] = name
            save_config(self.cfg)

    # --- System --------------------------------------------------------------
    def system_reader(self):
        """RAM, network, disk and downloads, once a second (no admin needed)."""
        speed = ram_speed()  # slow-ish query, done once
        paths = {"disk_r": r"\PhysicalDisk(_Total)\Disk Read Bytes/sec",
                 "disk_w": r"\PhysicalDisk(_Total)\Disk Write Bytes/sec",
                 "disk_idle": r"\PhysicalDisk(_Total)\% Idle Time"}
        # Per drive letter (C:, D:, …); volumes without a letter and _Total are skipped.
        drives = []
        for p in Pdh.expand(r"\LogicalDisk(*)\Disk Read Bytes/sec"):
            m = re.search(r"\(([A-Za-z]:)\)", p)
            if m:
                letter = m.group(1).upper()
                drives.append(letter)
                paths[f"dr_{letter}"] = p
                paths[f"dw_{letter}"] = p.replace("Disk Read Bytes/sec", "Disk Write Bytes/sec")
                paths[f"di_{letter}"] = p.replace("Disk Read Bytes/sec", "% Idle Time")
        for i, p in enumerate(Pdh.expand(r"\Network Interface(*)\Bytes Received/sec")):
            if not VIRTUAL_NIC_RE.search(p):
                paths[f"rx{i}"] = p
                paths[f"tx{i}"] = p.replace("Bytes Received/sec", "Bytes Sent/sec")
        try:
            pdh = Pdh(paths)
        except OSError:
            return
        dl_dir, partial_sizes = downloads_dir(), {}
        steam, bnet = SteamProgress(), BattleNetProgress()
        last, held = time.monotonic(), {}
        smooth = {}  # eased counter values: speeds drift over ~3 s instead of jumping every second
        while True:
            time.sleep(1)
            dt, last = time.monotonic() - last, time.monotonic()
            v = {}
            for k, x in pdh.read().items():
                prev = smooth.get(k)
                v[k] = x if x is None or prev is None else prev + RATE_EASING * (x - prev)
            smooth = v
            used, total = ram_usage()
            data = {"ram_used": used, "ram_total": total, "ram_speed": speed,
                    "rx": sum(x for k, x in v.items() if k.startswith("rx")),
                    "tx": sum(x for k, x in v.items() if k.startswith("tx")),
                    "disk_r": v.get("disk_r"), "disk_w": v.get("disk_w"),
                    "disk_busy": None if v.get("disk_idle") is None else max(0.0, 100 - min(100.0, v["disk_idle"])),
                    "drives": {L: (v[f"dr_{L}"], v[f"dw_{L}"],
                                   None if v.get(f"di_{L}") is None else max(0.0, 100 - min(100.0, v[f"di_{L}"])))
                               for L in sorted(drives) if v.get(f"dr_{L}") is not None and v.get(f"dw_{L}") is not None}}
            # Browser downloads in progress: partial files in Downloads that are still growing.
            # active = [(name, bytes/sec, fraction done or None)]
            active, now = [], time.monotonic()
            try:
                entries = [e for e in os.scandir(dl_dir) if e.is_file()
                           and os.path.splitext(e.name)[1].lower() in PARTIAL_EXTS]
            except OSError:
                entries = []
            seen = set()
            for e in entries:
                seen.add(e.path)
                # os.stat, not e.stat(): the size in a folder listing lags while a browser holds the file open.
                try:
                    size = os.stat(e.path).st_size
                except OSError:
                    continue
                prev = partial_sizes.get(e.path)
                if prev and size > prev[0]:
                    rate = (size - prev[0]) / max(now - prev[1], 0.001)
                    partial_sizes[e.path] = (size, now, now, rate)
                elif prev:
                    partial_sizes[e.path] = (size, now, prev[2], prev[3])
                else:
                    partial_sizes[e.path] = (size, now, 0.0, 0.0)
                _, _, grew_at, rate = partial_sizes[e.path]
                if now - grew_at < 10:  # still growing (not paused / abandoned)
                    # Browsers don't make the total size readable while downloading (Edge only saves its
                    # download history later), so browser downloads show name and speed, no %.
                    name = os.path.splitext(e.name)[0]
                    if re.fullmatch(r"Unconfirmed \d+", name):  # Chromium's placeholder until the real name is known
                        name = "Browser download"
                        n = sum(1 for a in active if a[0].startswith("Browser download"))
                        name += f" {n + 1}" if n else ""
                    active.append((name, rate, None))
            for path in list(partial_sizes):
                if path not in seen:
                    del partial_sizes[path]
            active += bnet.downloads()
            # Steam doesn't report its own speed: credit it with network traffic not used by the others.
            steam_rx = max(0.0, data["rx"] - sum(r for _, r, _ in active if isinstance(r, float)))
            games = steam_downloads() if steam_rx > 500_000 else []
            if games:
                app, frac = steam.progress([a for a, _ in games], steam_rx, dt)
                name = dict(games).get(app) or games[0][1] or "Steam"
                active.append((name, steam_rx, frac))
            # Keep each download listed for 10 s after it was last seen, so a brief stall doesn't make
            # it (and the › arrow) blink in and out.
            for item in active:
                held[item[0]] = (item, now)
            for key in [k for k, (_, t) in held.items() if now - t > 10]:
                del held[key]
            data["downloads"] = [item for item, _ in held.values()]
            self.sys = data

    def update_system(self):
        """Refresh System rows; returns a one-line summary for compact mode / tray."""
        d, parts = self.sys, []
        cpu_w, gpu_w = self.cpu.get("watts"), self.gpu_watts
        if cpu_w is not None or gpu_w is not None:
            wall = ((gpu_w or 0) + (cpu_w or 0) + OTHER_WATTS) / PSU_EFFICIENCY
            self.sys_power.set(f"≈ {wall:.0f} W", wall / PSU_BAR_MAX, level_color(wall / PSU_BAR_MAX, 0.7, 0.85))
            parts.append(f"≈{wall:.0f} W")
        if d.get("ram_total"):
            used, total = d["ram_used"] / 2**30, d["ram_total"] / 2**30
            text = f"{used:.1f} / {total:.0f} GB" + (f" · {d['ram_speed']} MT/s" if d.get("ram_speed") else "")
            self.sys_ram.set(text, used / total, level_color(used / total, 0.8, 0.92))
            parts.append(f"RAM {used:.0f}/{total:.0f} GB")
        if "rx" in d:
            self.net_peak = max(self.net_peak, d["rx"], d["tx"])
            self.sys_net.set(f"↓ {rate_text(d['rx'])}  ↑ {rate_text(d['tx'])}", d["rx"] / self.net_peak, ACCENT)
            parts.append(f"↓{rate_text(d['rx'])}")
        drives = d.get("drives") or {}
        self.sys_disk.show_arrow(len(drives) > 1)
        if self.disk_choice in drives:  # one drive picked with ›
            r, w, busy = drives[self.disk_choice]
            prefix = f"{self.disk_choice} "
        else:  # all drives (also if the picked drive has gone, e.g. a USB stick was removed)
            r, w, busy = d.get("disk_r"), d.get("disk_w"), d.get("disk_busy")
            prefix = "All " if len(drives) > 1 else ""
        if r is not None:
            busy = (busy or 0) / 100
            self.sys_disk.set(f"{prefix}R {rate_text(r)} · W {rate_text(w)}", busy, level_color(busy, 0.8, 0.95))
        dls = d.get("downloads")
        self.sys_dl.show_arrow(bool(dls) and len(dls) > 1)
        if dls:
            # Several at once: each gets DOWNLOAD_TURN_SECS, or click › for the next (sorted by name so the order stays put).
            dls = sorted(dls, key=lambda x: x[0].lower())
            if time.monotonic() - self.dl_shown_at >= DOWNLOAD_TURN_SECS:
                self.dl_index, self.dl_shown_at = self.dl_index + 1, time.monotonic()
            i = self.dl_index % len(dls)
            name, rate, frac = dls[i]
            limit = 14 if frac is not None else 16
            if len(dls) > 1:
                limit -= 4  # room for the "1/2 " counter
            name = name if len(name) <= limit else name[:limit - 1] + "…"
            pct = f" · {frac * 100:.0f}%" if frac is not None else ""
            count = f"{i + 1}/{len(dls)} " if len(dls) > 1 else ""
            # speed: bytes/sec, a label ("setting up"), or None when unknown (then left out)
            speed = rate if isinstance(rate, str) else rate_text(rate) if rate is not None else ""
            text = f"{count}{name}{pct}" + (f" · {speed}" if speed else "")
            parts.append(f"⬇ {frac * 100:.0f}%" if len(dls) == 1 and frac is not None else f"⬇ {len(dls)}")
            # Bar: how far the shown download has got, or its speed if the size is unknown.
            bar = frac if frac is not None else min(1.0, (rate if isinstance(rate, float) else 0) / self.net_peak)
            self.sys_dl.set(text, bar, ACCENT)
        elif dls is not None:
            self.sys_dl.set("none", 0, DIM)
        return " · ".join(parts)

    def next_disk(self, _event=None):
        """› on the Disk row: All → C: → D: → … → All. Remembered between runs."""
        options = ["All"] + list((self.sys.get("drives") or {}).keys())
        i = options.index(self.disk_choice) if self.disk_choice in options else 0
        self.disk_choice = options[(i + 1) % len(options)]
        self.cfg["disk"] = self.disk_choice
        save_config(self.cfg)
        self.update_system()

    def next_download(self, _event=None):
        """› on the Downloads row: show the next download now (and give it a full turn)."""
        self.dl_index, self.dl_shown_at = self.dl_index + 1, time.monotonic()
        self.update_system()

    # --- CPU ---------------------------------------------------------------
    def cpu_reader(self):
        """Usage, clock and package power from Windows counters; temperature from Core Temp / LHM."""
        try:
            pdh = Pdh({
                "util": r"\Processor Information(_Total)\% Processor Utility",
                "perf": r"\Processor Information(_Total)\% Processor Performance",
                "base": r"\Processor Information(_Total)\Processor Frequency",
                "power_mw": r"\Energy Meter(rapl_package0_pkg)\Power",
            })
        except OSError:
            return
        tick = 0
        while True:
            time.sleep(1)
            v = pdh.read()
            data = {"util": v.get("util")}
            if v.get("perf") is not None and v.get("base"):
                data["mhz"] = v["base"] * v["perf"] / 100
            if v.get("power_mw") is not None:
                data["watts"] = v["power_mw"] / 1000
            if tick % 2 == 0:  # temperature every 2 s
                self._cpu_temp = coretemp_temp()
                self._cpu_temp_src = "Core Temp"
                if self._cpu_temp is None:
                    self._cpu_temp = lhm_temp()
                    self._cpu_temp_src = "LibreHardwareMonitor"
            data["temp"] = getattr(self, "_cpu_temp", None)
            self.cpu = data
            tick += 1

    def update_cpu(self):
        """Refresh CPU rows; returns a one-line summary for compact mode / tray."""
        d = self.cpu
        parts = []
        w = d.get("watts")
        if w is not None:
            self.cpu_peak_w = max(self.cpu_peak_w, w)
            self.cpu_power.set(f"{w:.0f} W", w / self.cpu_peak_w, level_color(w / self.cpu_peak_w, 0.8, 0.95))
            parts.append(f"{w:.0f} W")
        else:
            self.cpu_power.set("not available", 0, DIM)
        u = d.get("util")
        if u is not None:
            self.cpu_usage.set(f"{u:.0f}%", u / 100, level_color(u / 100))
            parts.append(f"{u:.0f}%")
        mhz = d.get("mhz")
        if mhz:
            self.cpu_clock.set(f"{mhz / 1000:.2f} GHz", mhz / 5000, ACCENT)
        t = d.get("temp")
        if t is not None:
            self.cpu_temp.set(f"{t:.0f} °C", t / 95, level_color(t, 75, 85))
            parts.append(f"{t:.0f}°C")
        else:
            self.cpu_temp.set("needs admin helper (menu)" if not self.admin_features else "waiting for admin helper", 0, DIM)
        return "CPU " + " · ".join(parts) if parts else ""

    # --- FPS (written by monitor_admin.pyw from Intel PresentMon) --------
    def update_fps(self):
        """Show FPS of the program in front if it's drawing frames; returns '144 FPS' or ''."""
        fps = None
        try:
            with open(FPS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if time.time() - data.get("time", 0) < 3:
                fg = ctypes.wintypes.DWORD()
                user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), ctypes.byref(fg))
                pid = fg.value
                if pid == os.getpid():  # clicking the widget's tabs shouldn't hide the game's FPS
                    pid = self.last_game_pid
                for p in data.get("procs", []):
                    if p["pid"] == pid and p["fps"] >= 1 and p["app"].lower() not in NON_GAMES:
                        fps = p["fps"]
                        self.last_game_pid = pid
                        break
        except (OSError, ValueError, KeyError, TypeError):
            pass
        if fps is None:
            if self.fps_shown:
                self.fps_row.frame.pack_forget()
                self.fps_shown = False
            return ""
        if not self.fps_shown:
            self.fps_row.frame.pack(fill="x", padx=12, pady=(6, 0),
                                    before=getattr(self, "gpu_note", None) or
                                    (self.usage.frame if self.any_gpu else self.power.frame))
            self.fps_shown = True
        self.fps_row.set(f"{fps:.0f} FPS · {1000 / fps:.1f} ms", fps / FPS_BAR_MAX, ACCENT)
        return f"{fps:.0f} FPS"

    # --- Ollama tokens/s (read from Ollama's own log) --------------------
    def ollama_log_reader(self):
        """Follow server.log; collect finished-reply speeds and live speed readings."""
        path = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Ollama", "server.log")
        pos, rest, seeding = None, "", True
        while True:
            try:
                size = os.path.getsize(path)
                if pos is None:
                    pos = max(0, size - 400_000)  # seed the average from recent history
                elif size < pos:
                    pos, rest = 0, ""  # log was rotated (Ollama restarted)
                if size > pos:
                    with open(path, "rb") as f:
                        f.seek(pos)
                        data = f.read(size - pos)
                    pos = size
                    lines = (rest + data.decode("utf-8", "replace")).split("\n")
                    rest = lines.pop()
                    for line in lines:
                        m = PROMPT_RE.search(line)
                        if m:
                            self.ai_prompt = (int(m.group(2)), float(m.group(1)))
                            continue
                        m = NCTX_RE.search(line)
                        if m:
                            self.ai_nctx = int(m.group(1))
                        m = CTX_USED_RE.search(line)
                        if m and self.ai_nctx:
                            self.ai_ctx = (int(m.group(1)), self.ai_nctx)
                            continue
                        m = EVAL_RE.search(line)
                        if m:
                            ms, tokens = float(m.group(1)), int(m.group(2))
                            if tokens >= TPS_MIN_TOKENS and ms > 0:
                                self.tps_hist.append((tokens, ms))
                            self.tps_live = None  # reply finished
                            continue
                        m = LIVE_RE.search(line)
                        if m and not seeding:
                            self.tps_live = (float(m.group(1)), time.monotonic())
                seeding = False
            except OSError:
                pos, rest = None, ""
            time.sleep(1)

    def tps_values(self):
        """(average, last, live) tok/s; None where not available."""
        hist = list(self.tps_hist)
        avg = sum(t for t, _ in hist) / (sum(ms for _, ms in hist) / 1000) if hist else None
        last = hist[-1][0] / (hist[-1][1] / 1000) if hist else None
        live = None
        if self.tps_live and time.monotonic() - self.tps_live[1] < 5:
            live = self.tps_live[0]
        return avg, last, live

    def show_tps_row(self, show):
        if show and not self.tps_shown:
            self.tps.frame.pack(fill="x", padx=12, pady=(6, 0), before=self.spacer)
        elif not show and self.tps_shown:
            self.tps.frame.pack_forget()
        self.tps_shown = show

    def update_tps(self):
        """Refresh the tokens/s row; returns a short text for compact mode / tray ('' if none)."""
        now = time.monotonic()
        if now - self.ollama_checked > 30:  # notice Ollama being installed or removed
            self.ollama_checked = now
            self.has_ollama = ollama_installed()
            self.show_tps_row(self.has_ollama)
            self.show_ai_tab(self.has_ollama)
        if not self.has_ollama:
            return ""
        avg, last, live = self.tps_values()
        if live is not None:
            self.tps.set(f"⚡ {live:.0f} now" + (f" · {avg:.0f} avg" if avg else ""), live / TPS_BAR_MAX, ACCENT)
            return f"⚡{live:.0f} tok/s"
        if avg is not None:
            self.tps.set(f"{avg:.0f} avg · last {last:.0f}", avg / TPS_BAR_MAX, DIM)
            return f"{avg:.0f} tok/s"
        self.tps.set("no replies yet", 0, DIM)
        return ""

    # --- Local AI tab (Ollama API) ----------------------------------------
    def ollama_api_reader(self):
        """Loaded models every 2 s; version and settings now and then (own thread)."""
        tick = 0
        while True:
            if self.has_ollama:
                try:
                    self.ai_ps = ollama_get("/api/ps").get("models", [])
                    if tick % 30 == 0 or not self.ai_version:
                        self.ai_version = ollama_get("/api/version").get("version", "")
                except (OSError, ValueError):
                    self.ai_ps, self.ai_version = None, ""
                if tick % 15 == 0:
                    self.ai_env = ollama_settings()
            tick += 1
            time.sleep(2)

    def unload_model(self, name):
        def work():
            import urllib.request
            try:
                req = urllib.request.Request(OLLAMA_URL + "/api/generate", data=json.dumps(
                    {"model": name, "keep_alive": 0}).encode(), headers={"Content-Type": "application/json"})
                urllib.request.urlopen(req, timeout=30).read()
            except OSError:
                pass
        threading.Thread(target=work, daemon=True).start()

    def bind_common(self, w):
        """Drag + right-click menu, same as every other widget (for widgets created after start-up)."""
        w.bind("<ButtonPress-1>", self.start_drag)
        w.bind("<B1-Motion>", self.drag)
        w.bind("<ButtonRelease-1>", self.end_drag)
        w.bind("<Button-3>", self.show_menu)

    def make_model_row(self, name):
        f = tk.Frame(self.ai_models_box, bg=BG)
        f.pack(fill="x", padx=12, pady=(6, 0))
        top = tk.Frame(f, bg=BG)
        top.pack(fill="x")
        shown = name[:-7] if name.endswith(":latest") else name  # Ollama's default tag adds nothing
        short = shown if len(shown) <= 20 else shown[:19] + "…"
        tk.Label(top, text=short, bg=BG, fg=FG, font=F(9, True)).pack(side="left")
        close = tk.Label(top, text="✕", bg=BG, fg=DIM, font=F(9), padx=4, cursor="hand2")
        close.pack(side="right")
        size = tk.Label(top, text="", bg=BG, fg=FG, font=F(9))
        size.pack(side="right")
        info = tk.Label(f, text="", bg=BG, fg=DIM, font=F(8), anchor="w")
        info.pack(fill="x")
        bar = tk.Canvas(f, width=1, height=Row.bar_h, bg=CARD, highlightthickness=0, bd=0)
        bar.pack(fill="x", pady=(2, 0))
        fill = bar.create_rectangle(0, 0, 0, 4, fill=ACCENT, width=0)
        for w in self.all_widgets(f):
            self.bind_common(w)
        close.bind("<ButtonRelease-1>", lambda _e, n=name: self.unload_model(n), add="+")
        close.bind("<ButtonPress-1>", self.auto_lock, add="+")
        close.bind("<Enter>", lambda _e: close.config(fg=HOT, bg=CARD))
        close.bind("<Leave>", lambda _e: close.config(fg=DIM, bg=BG))
        self.ai_close_btns.append(close)
        row = {"frame": f, "size": size, "info": info, "bar": bar, "fill": fill, "close": close, "frac": 0.0}
        bar.bind("<Configure>", lambda _e, r=row: self.draw_model_bar(r), add="+")
        return row

    def update_ai(self):
        """Refresh the AI tab; returns a one-line summary for compact mode ('' if nothing to say)."""
        if not self.has_ollama:
            return ""
        models = self.ai_ps
        running = models is not None
        self.ai_title.config(text=f"Ollama {self.ai_version}".strip() if running else "Ollama · not running")
        self.ai_status.config(fg="#43b581" if running else HOT)
        models = models or []
        # Model rows: add/remove when the set of loaded models changes, otherwise just update text.
        names = [m.get("name", "?") for m in models]
        for gone in [n for n in self.ai_model_rows if n not in names]:
            row = self.ai_model_rows.pop(gone)
            self.ai_close_btns.remove(row["close"])
            row["frame"].destroy()
        for n in names:
            if n not in self.ai_model_rows:
                self.ai_model_rows[n] = self.make_model_row(n)
        if names:
            self.ai_none.pack_forget()
        elif not self.ai_none.winfo_ismapped():
            self.ai_none.pack(anchor="w", padx=12, pady=(6, 0))
        ai_vram = 0
        for m in models:
            row = self.ai_model_rows[m.get("name", "?")]
            size, vram = m.get("size", 0) or 0, m.get("size_vram", 0) or 0
            ai_vram += vram
            gpu = vram / size if size else 0
            split = "100% GPU" if gpu >= 0.995 else ("CPU only" if gpu < 0.005 else f"{gpu * 100:.0f}% GPU")
            row["size"].config(text=f"{short_gb(size)} GB · {split}", fg=FG if gpu >= 0.995 else WARN)
            ctx = m.get("context_length")
            bits = [f"{ctx // 1024}k context" if ctx and ctx >= 1024 else "", unloads_in(m.get("expires_at"))]
            row["info"].config(text=" · ".join(b for b in bits if b))
            row["frac"] = gpu
            row["bar"].itemconfig(row["fill"], fill=ACCENT if gpu >= 0.995 else WARN)
            self.draw_model_bar(row)
        # Speeds (from Ollama's log).
        avg, last, live = self.tps_values()
        if live is not None:
            self.ai_gen.set(f"⚡ {live:.0f} now" + (f" · {avg:.0f} avg" if avg else ""), live / TPS_BAR_MAX, ACCENT)
        elif avg is not None:
            self.ai_gen.set(f"{avg:.0f} avg · last {last:.0f}", avg / TPS_BAR_MAX, DIM)
        else:
            self.ai_gen.set("no replies yet", 0, DIM)
        if self.ai_prompt and self.ai_prompt[1] > 0:
            tokens, ms = self.ai_prompt
            rate = tokens / (ms / 1000)
            self.ai_prompt_row.set(f"{rate:,.0f} tok/s · {ms / 1000:.1f} s", rate / PROMPT_BAR_MAX, ACCENT)
        else:
            self.ai_prompt_row.set("--", 0, DIM)
        if self.ai_ctx:
            used, size = self.ai_ctx
            frac = used / size if size else 0
            self.ai_ctx_row.set(f"{used:,} / {size // 1024}k", frac, level_color(frac, 0.75, 0.9))
        else:
            self.ai_ctx_row.set("--", 0, DIM)
        # VRAM split: AI models vs everything else (games, browser, Windows), from nvidia-smi totals.
        d = self.latest
        if d:
            try:
                used, total = float(d[5]) * 2**20, float(d[6]) * 2**20
                ai = min(ai_vram, used)
                self.ai_vram.set(f"{short_gb(ai)} · {short_gb(used - ai)} / {total / 2**30:.0f} GB", ai / total,
                                 ACCENT, (used - ai) / total)
            except (ValueError, ZeroDivisionError):
                pass
        elif self.any_gpu and self.any_gpu["total"]:
            used, total = self.any_gpu["used"], self.any_gpu["total"]
            ai = min(ai_vram, used)
            self.ai_vram.set(f"{short_gb(ai)} · {short_gb(used - ai)} / {total / 2**30:.0f} GB", ai / total,
                             ACCENT, (used - ai) / total)
        self.ai_settings.config(text=settings_text(self.ai_env))
        # Compact summary.
        if not running:
            return "AI · Ollama not running"
        speed = f"⚡{live:.0f} tok/s" if live is not None else (f"{avg:.0f} tok/s" if avg else "")
        if models:
            top = max(models, key=lambda m: m.get("size", 0))
            size, vram = top.get("size", 0) or 0, top.get("size_vram", 0) or 0
            nm = top.get("name", "?").split(":")[0]
            nm = nm if len(nm) <= 14 else nm[:13] + "…"
            gpu = f"{vram / size * 100:.0f}% GPU" if size else ""
            extra = f" +{len(models) - 1}" if len(models) > 1 else ""
            return " · ".join(x for x in (f"AI {nm}{extra}", gpu, speed) if x)
        return " · ".join(x for x in ("AI no model loaded", speed) if x)

    # --- global hotkey ---------------------------------------------------
    def hotkey_listener(self):
        """Register Ctrl+Alt+G (hide/show) and Ctrl+Alt+T (switch tab) system-wide (own thread)."""
        mods = MOD_CONTROL | MOD_ALT | MOD_NOREPEAT
        user32.RegisterHotKey(None, 1, mods, HOTKEY_VK)       # fails quietly if another app owns it
        user32.RegisterHotKey(None, 2, mods, HOTKEY_TAB_VK)
        actions = {1: self.toggle_visible, 2: self.next_tab}
        msg = ctypes.wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY and msg.wParam in actions:
                self.actions.put(actions[msg.wParam])

    def poll_actions(self):
        while not self.actions.empty():
            self.actions.get_nowait()()
        self.update_passthrough()
        if self.locked and not self.resizing:
            self.keep_on_screen()
        elif not self.resizing:
            # Unlocked: the user places it, so track its width; otherwise locking would see a stale width
            # and shift the window by the difference.
            self._last_w = self.root.winfo_reqwidth()
        if not self.resizing:
            self.fit_width()
        self.root.after(100, self.poll_actions)

    def fit_width(self, grow_only=True):
        """Every tab gets the width of the widest one, so switching tabs never shifts the window sideways.
        Grows when a tab's content gets wider; shrinks back only when the size is changed."""
        need = max([round(self.base_w * self.scale)] + [p.winfo_reqwidth() for p in self.pages.values()])
        cur = int(self.width_spacer.cget("width"))
        if need > cur or (not grow_only and need != cur):
            self.width_spacer.config(width=need)

    def keep_on_screen(self):
        """Keep the window inside its monitor's work area, e.g. when compact text grows past the right edge."""
        wa = work_area(self.hwnd())
        if wa is None:
            return
        x, y = self.root.winfo_x(), self.root.winfo_y()
        w, h = self.root.winfo_reqwidth(), self.root.winfo_reqheight()  # real size, even before first paint
        last_w, self._last_w = getattr(self, "_last_w", w), w
        if w != last_w and x + last_w / 2 > (wa.left + wa.right) / 2:
            x -= w - last_w  # on the right half: grow/shrink leftward so the right-edge gap stays put
        nx = max(wa.left, min(x, wa.right - w))
        ny = max(wa.top, min(y, wa.bottom - h))
        if (nx, ny) != (self.root.winfo_x(), self.root.winfo_y()):
            self.root.geometry(f"+{nx}+{ny}")
            self.root.update_idletasks()  # apply now, so the next check reads the new position

    def cursor_over_tabs(self):
        """True if the mouse is over the clickable controls: the tab strip, or the ☰ in compact mode."""
        if not self.visible:
            return False
        areas = [self.compact_ctrl] if self.compact else [self.titlebar, self.tabbar] + [
            b for b in self.ai_close_btns + [r.arrow for r in self.arrow_rows] + list(self.grips.values())
            if b.winfo_ismapped()]  # model ✕ buttons, › arrows, resize grip
        pt = ctypes.wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        for area in areas:
            x, y = area.winfo_rootx(), area.winfo_rooty()
            if x <= pt.x <= x + area.winfo_width() and y <= pt.y <= y + area.winfo_height():
                return True
        return False

    def update_passthrough(self):
        """Click-through everywhere except the tab bar while the mouse is over it (always when hidden)."""
        want = (not self.visible) or (self.clickthrough and self.locked and not self.cursor_over_tabs())
        if want == self.passthrough:
            return
        h = self.hwnd()
        style = user32.GetWindowLongW(h, GWL_EXSTYLE)
        style = (style | WS_EX_LAYERED | WS_EX_TRANSPARENT) if want else (style & ~WS_EX_TRANSPARENT)
        user32.SetWindowLongW(h, GWL_EXSTYLE, style)
        self.passthrough = want

    def swap_view(self, change):
        """Run change() (hide/show, compact on/off) and put the window straight into its final spot: on the right
        half of the screen the right edge stays put, on the left half the left edge. Without this the window
        first resizes in place and a moment later slides over (keep_on_screen), which looks like a jump."""
        x, y = self.root.winfo_x(), self.root.winfo_y()
        w, h = self.root.winfo_width(), self.root.winfo_height()
        wa = work_area(self.hwnd())
        right_side = wa is not None and x + w / 2 > (wa.left + wa.right) / 2
        self.root.geometry(f"{w}x{h}+{x}+{y}")  # hold the current size while the contents change
        change()
        self.root.update_idletasks()
        nw, nh = self.root.winfo_reqwidth(), self.root.winfo_reqheight()
        nx = x + w - nw if right_side else x
        self.root.geometry(f"{nw}x{nh}+{nx}+{y}")  # new size and position in one step
        self.root.update_idletasks()
        self.root.geometry("")  # back to sizing itself from its contents
        self.root.geometry(f"+{nx}+{y}")
        self._last_w = nw

    def toggle_visible(self):
        self.swap_view(self._toggle_visible)

    def draw_hidden_badge(self):
        """Rounded badge in the widget's colours: logo bars, 'Ctrl+Alt+G' bright, 'show monitor' grey.
        Drawn when hiding, so it matches the current size. Outside the badge the window is see-through."""
        c = self.hidden_label
        c.delete("all")
        key_font, text_font = F(9, True), F(9)
        k = text_scale(self.scale) * self.root.winfo_fpixels("1p") * 72 / 96  # icon size follows the text
        line = key_font.metrics("linespace")
        h = line + round(8 * k)
        pad, gap = h // 2, round(6 * k)
        logo_w = round(12 * k)
        key_w, text_w = key_font.measure("Ctrl+Alt+G"), text_font.measure("show monitor")
        w = pad + logo_w + gap + key_w + gap + text_w + pad
        c.config(width=w, height=h)
        r = h - 1  # pill: two half-circles joined by a rectangle
        c.create_oval(0, 0, r, r, fill=BG, outline=CARD)
        c.create_oval(w - 1 - r, 0, w - 1, r, fill=BG, outline=CARD)
        c.create_rectangle(h // 2, 0, w - 1 - h // 2, r, fill=BG, outline="")
        c.create_line(h // 2, 0, w - 1 - h // 2, 0, fill=CARD)
        c.create_line(h // 2, r, w - 1 - h // 2, r, fill=CARD)
        x, base = pad, h / 2 + line * 0.32
        bar_w = logo_w / 4.4
        for i, bh in enumerate((0.5, 0.85, 0.65, 1.0)):  # the app icon's four bars
            bx = x + i * bar_w * 1.15
            c.create_rectangle(bx, base - line * 0.62 * bh, bx + bar_w * 0.8, base, fill=ACCENT, width=0)
        x += logo_w + gap
        c.create_text(x, h / 2, text="Ctrl+Alt+G", font=key_font, fill=FG, anchor="w")
        c.create_text(x + key_w + gap, h / 2, text="show monitor", font=text_font, fill=DIM, anchor="w")

    def _toggle_visible(self):
        """Hide = fully see-through, leaving only a 'Ctrl+Alt+G show monitor' line; show = back to normal."""
        view = self.compact_view if self.compact else self.full
        if self.visible:
            view.pack_forget()
            self.root.configure(bg=HIDDEN_KEY)
            self.root.attributes("-transparentcolor", HIDDEN_KEY)
            self.draw_hidden_badge()
            self.hidden_label.pack()
        else:
            self.hidden_label.pack_forget()
            self.root.attributes("-transparentcolor", "")
            self.root.configure(bg=BG)
            view.pack()
            self.root.attributes("-topmost", self.topmost)
            self.root.lift()
        self.visible = not self.visible
        self.update_passthrough()  # hidden: clicks always pass through the leftover text

    def toggle_compact(self):
        self.swap_view(self._toggle_compact)

    def _toggle_compact(self):
        self.compact = not self.compact
        if not self.visible:
            pass  # hidden: the new layout appears when it's shown again
        elif self.compact:
            self.full.pack_forget()
            self.compact_view.pack()
        else:
            self.compact_view.pack_forget()
            self.full.pack()
        self.cfg["compact"] = self.compact
        save_config(self.cfg)
        if self.tray:
            self.tray.update_menu()

    def hwnd(self):
        return user32.GetParent(self.root.winfo_id())

    def toggle_clickthrough(self):
        self.clickthrough = not self.clickthrough
        self.update_passthrough()  # applies (or removes) click-through right away
        self.cfg["clickthrough"] = self.clickthrough
        save_config(self.cfg)
        if self.tray:
            self.tray.update_menu()

    def opacity_pct(self):
        return round(self.cfg.get("alpha", DEFAULT_ALPHA) * 100)

    def ask_clear_vram(self):
        """⏏ on the VRAM row: say what Clear VRAM does, then do it if the user agrees."""
        from tkinter import messagebox
        if messagebox.askokcancel(
                "Clear VRAM",
                "Free up your graphics card for gaming?\n\n"
                "Ollama keeps A.I. models loaded in video memory (VRAM) after you use them. "
                "Clearing unloads them, so games get that memory back and run smoother.\n\n"
                "Nothing is deleted: a model just loads again (a few seconds) the next time you use it.",
                icon="question", parent=self.root):
            self.clear_vram()

    def clear_vram(self):
        """Unload every model Ollama has in memory (keep_alive=0). Runs in the background."""
        def work():
            import urllib.request
            base = "http://127.0.0.1:11434"
            try:
                with urllib.request.urlopen(base + "/api/ps", timeout=3) as r:
                    names = [m["name"] for m in json.loads(r.read()).get("models", [])]
                for name in names:
                    req = urllib.request.Request(base + "/api/generate", data=json.dumps(
                        {"model": name, "keep_alive": 0}).encode(), headers={"Content-Type": "application/json"})
                    urllib.request.urlopen(req, timeout=30).read()
                msg = f"Unloaded {len(names)} model(s)" if names else "No Ollama models were loaded"
            except OSError:
                msg = "Ollama isn't running"
            if self.tray:
                try:
                    self.tray.notify(msg, APP_NAME)
                except Exception:
                    pass
        threading.Thread(target=work, daemon=True).start()

    def toggle_admin_features(self):
        self.admin_features = not self.admin_features
        self.cfg["admin_features"] = self.admin_features
        save_config(self.cfg)
        if self.admin_features:
            start_helper()  # the helper stops by itself when this setting is off and the app closes
        if self.tray:
            self.tray.update_menu()

    # --- updates (manual: only when the user clicks "Check for updates") -----
    def check_updates(self):
        """Ask GitHub for the latest release. Newer: offer to download + install it (installer copy) or open
        the download page (portable / source copy). Network work runs in a thread; dialogs on the Tk thread."""
        if getattr(self, "update_busy", False):
            return
        self.update_busy = True

        def work():
            import urllib.request
            try:
                req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/releases/latest",
                                             headers={"User-Agent": APP_ID, "Accept": "application/vnd.github+json"})
                with urllib.request.urlopen(req, timeout=10) as r:
                    rel = json.loads(r.read())
                self.actions.put(lambda: self.update_found(rel))
            except (OSError, ValueError):
                self.actions.put(lambda: self.update_failed("Couldn't reach GitHub to check for updates."))
        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def version_tuple(v):
        return tuple(int(x) for x in re.findall(r"\d+", v)[:3])

    def update_found(self, rel):
        from tkinter import messagebox
        self.update_busy = False
        latest = rel.get("tag_name", "").lstrip("v")
        page = rel.get("html_url") or f"https://github.com/{REPO}/releases/latest"
        if not latest or self.version_tuple(latest) <= self.version_tuple(APP_VERSION):
            messagebox.showinfo("Check for updates", f"You have the latest version (v{APP_VERSION}).", parent=self.root)
            return
        setup = next((a for a in rel.get("assets", []) if a.get("name", "").endswith("-Setup.exe")), None)
        installed = FROZEN and os.path.exists(os.path.join(BASE_DIR, "unins000.exe"))
        if not (installed and setup):  # portable zip or running from source: let the user download it
            if messagebox.askyesno("Update available",
                                   f"Version {latest} is available (you have {APP_VERSION}).\n\n"
                                   "Open the download page?", parent=self.root):
                os.startfile(page)
            return
        if not messagebox.askyesno("Update available",
                                   f"Version {latest} is available (you have {APP_VERSION}).\n\n"
                                   "Download and install it now? The monitor closes for a few seconds "
                                   "and starts again by itself.\n\n"
                                   "Windows will ask for permission, like the first install.",
                                   icon="question", parent=self.root):
            return
        self.update_busy = True
        self.notify(f"Downloading version {latest}…")
        threading.Thread(target=self.download_update, args=(rel, setup, page), daemon=True).start()

    def download_update(self, rel, asset, page):
        """Download the installer, check its SHA-256 against GitHub's, then run it silently."""
        import hashlib
        import urllib.request
        want = (asset.get("digest") or "").removeprefix("sha256:").lower()
        if not want:  # older releases: the SHA-256 table in the release notes
            m = re.search(re.escape(asset["name"]) + r"\W+([0-9a-fA-F]{64})", rel.get("body") or "")
            want = m.group(1).lower() if m else ""
        if not want:
            self.actions.put(lambda: self.update_failed("This release has no checksum to verify the download."))
            return
        folder = os.path.join(DATA_DIR, "updates")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, os.path.basename(asset["name"]))
        try:
            req = urllib.request.Request(asset["browser_download_url"], headers={"User-Agent": APP_ID})
            h = hashlib.sha256()
            with urllib.request.urlopen(req, timeout=60) as r, open(path, "wb") as f:
                for chunk in iter(lambda: r.read(1 << 20), b""):
                    h.update(chunk)
                    f.write(chunk)
        except OSError:
            self.actions.put(lambda: self.update_failed("The download didn't finish."))
            return
        if h.hexdigest() != want:
            try:
                os.remove(path)
            except OSError:
                pass
            self.actions.put(lambda: self.update_failed("The download didn't match its checksum, so it wasn't run."))
            return

        def run():
            self.update_busy = False
            # "open" shows the Windows permission prompt (the installer needs admin); it closes this app itself.
            r = ctypes.windll.shell32.ShellExecuteW(None, "open", path, "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART",
                                                    None, 1)
            if r <= 32:  # e.g. the permission prompt was cancelled
                self.update_failed("The installer didn't start.", ask_page=False)
        self.actions.put(run)

    def update_failed(self, why, ask_page=True):
        from tkinter import messagebox
        self.update_busy = False
        if ask_page:
            if messagebox.askyesno("Check for updates", f"{why}\n\nOpen the download page instead?",
                                   icon="warning", parent=self.root):
                os.startfile(f"https://github.com/{REPO}/releases/latest")
        else:
            messagebox.showwarning("Check for updates", why, parent=self.root)

    def notify(self, msg):
        if self.tray:
            try:
                self.tray.notify(msg, APP_NAME)
            except Exception:
                pass

    def show_about(self):
        win = tk.Toplevel(self.root)
        win.title(f"About {APP_NAME}")
        win.configure(bg=BG)
        win.attributes("-topmost", True)
        win.resizable(False, False)
        text = (f"{APP_NAME}  v{APP_VERSION}\n\n"
                "Free system monitor for local AI and gaming.\n"
                "© 2026 jeff829921 · MIT license (open source)\n\n"
                "Includes third-party software:\n"
                "  • Intel PresentMon (MIT license) - FPS\n"
                "  • LibreHardwareMonitor (MPL-2.0) - CPU temperature, AMD / Intel GPU temperature\n"
                "  • pystray (LGPL-3.0), Pillow (HPND), Python (PSF)\n\n"
                "Full license texts are in the 'licenses' folder.\n"
                "Not affiliated with NVIDIA, AMD, Intel, Meta or Ollama.")
        tk.Label(win, text=text, bg=BG, fg=FG, font=F(10), justify="left", padx=18, pady=14).pack()
        row = tk.Frame(win, bg=BG)
        row.pack(pady=(0, 14))
        if DONATE_URL:
            tk.Button(row, text="♥ Support this app", command=lambda: os.startfile(DONATE_URL)).pack(side="left", padx=4)
        lic = os.path.join(BASE_DIR, "licenses")
        if os.path.isdir(lic):
            tk.Button(row, text="Open licenses folder", command=lambda: os.startfile(lic)).pack(side="left", padx=4)
        tk.Button(row, text="Close", command=win.destroy).pack(side="left", padx=4)

    def opacity_action(self, pct):
        return lambda: self.actions.put(lambda: self.set_opacity(pct))

    def set_opacity(self, pct):
        self.cfg["alpha"] = pct / 100
        self.root.attributes("-alpha", pct / 100)
        save_config(self.cfg)
        if self.tray:
            self.tray.update_menu()

    def toggle_startup(self):
        self.startup = not self.startup
        set_startup(self.startup)
        if self.tray:
            self.tray.update_menu()

    # --- window behaviour ----------------------------------------------
    def make_lock_btn(self, parent):
        return tk.Canvas(parent, width=18, height=18, bg=BG, highlightthickness=0, bd=0, cursor="hand2")

    def draw_locks(self):
        """Padlock: closed and grey when locked, open and blue when the widget can be dragged."""
        k = text_scale(getattr(self, "scale", 1.0))
        for c in self.lock_btns:
            c.delete("all")
            c.config(width=round(18 * k), height=round(18 * k))
            col = DIM if self.locked else ACCENT
            c.create_rectangle(4, 9, 14, 16, fill=col, outline=col)            # body
            if self.locked:
                c.create_arc(6, 2, 12, 12, start=0, extent=180, style="arc", outline=col, width=2)
                c.create_line(6, 7, 6, 9, fill=col, width=2)
                c.create_line(12, 7, 12, 9, fill=col, width=2)
            else:  # shackle raised and open on the right
                c.create_arc(6, 0, 12, 10, start=0, extent=180, style="arc", outline=col, width=2)
                c.create_line(6, 5, 6, 9, fill=col, width=2)
            if k != 1.0:
                c.scale("all", 0, 0, k, k)

    def auto_lock(self, _e=None):
        if not self.locked:
            self.toggle_lock()

    def toggle_lock(self):
        self.locked = not self.locked
        self.draw_locks()
        self.show_grips()
        self.update_passthrough()  # unlocked: the whole widget catches clicks so it can be grabbed
        self.cfg["locked"] = self.locked
        save_config(self.cfg)
        if self.tray:
            self.tray.update_menu()

    # --- size (corner grips) ----------------------------------------------
    def draw_logo(self):
        """The app icon's four bars (same shape as the tray / .exe icon), at the current size."""
        k = text_scale(self.scale)
        self.logo.config(width=round(14 * k), height=round(12 * k))
        self.logo.delete("all")
        for i, h in enumerate((6, 10, 8, 12)):
            self.logo.create_rectangle(i * 3.5 * k, (12 - h) * k, (i * 3.5 + 2.5) * k, 12 * k, fill=ACCENT, width=0)

    def draw_grip(self, g, col=None):
        """Classic size grip: six small dots in a triangle pointing at its corner (sized for DPI and widget size)."""
        g.col = col or g.col
        k = self.root.winfo_fpixels("1i") / 96 * text_scale(self.scale)
        n = round(11 * k)
        g.config(width=n, height=n)
        g.delete("all")
        for x, y in ((8, 2), (5, 5), (8, 5), (2, 8), (5, 8), (8, 8)):
            if g.side == "left":
                x = 10 - x  # mirrored: points at the bottom-left corner
            g.create_rectangle(round(x * k), round(y * k), round((x + 2) * k), round((y + 2) * k), fill=g.col, width=0)

    def draw_model_bar(self, row):
        row["bar"].coords(row["fill"], 0, 0, row["bar"].winfo_width() * row["frac"], Row.bar_h)

    def set_size(self, scale, save=False):
        """Scale text, bars, width and icons together. 1.0 = original size."""
        try:
            scale = float(scale)
        except (TypeError, ValueError):
            scale = 1.0
        scale = round(max(SCALE_MIN, min(SCALE_MAX, scale)), 3)
        old, self.scale = self.scale, scale
        if scale != old:
            set_font_scale(text_scale(scale))
            self.width_spacer.config(width=round(self.base_w * scale))
            small = scale < SHORT_LABELS_BELOW
            for r in Row.all:
                r.label.config(text=r.short_label if small else r.full_label)
            self.hint_label.config(text="Ctrl+Alt+T tab · Ctrl+Alt+G hide" if small
                                   else "Ctrl+Alt+T  switch tab   ·   Ctrl+Alt+G  hide")
            bar_h = max(3, round(4 * text_scale(scale)))
            if bar_h != Row.bar_h:
                Row.bar_h = bar_h
                for r in Row.all:
                    r.bar.config(height=bar_h)
                for row in self.ai_model_rows.values():
                    row["bar"].config(height=bar_h)
            for r in Row.all:
                r._draw()
            for row in self.ai_model_rows.values():
                self.draw_model_bar(row)
            self.draw_logo()
            self.draw_locks()
            for g in self.grips.values():
                self.draw_grip(g)
            self.root.update_idletasks()     # measure every tab at the new size...
            self.fit_width(grow_only=False)  # ...and use the widest one's width
        if save:
            self.cfg["scale"] = scale
            save_config(self.cfg)

    def show_grips(self):
        """Resize grips appear only while the padlock is open."""
        for side, g in self.grips.items():
            if self.locked and not self.resizing:
                g.place_forget()
            else:
                g.place(**self.grip_places[side])
                tk.Misc.lift(g)  # Canvas.lift raises drawn items; this raises the widget itself

    def start_resize(self, e, grip):
        # Locked while dragging (padlock shows it); the previous state comes back when the mouse is let go.
        self.resizing = True
        self.reset_done = False
        self.was_unlocked = not self.locked
        if self.was_unlocked:
            self.locked = True
            self.draw_locks()
        x, y = self.root.winfo_x(), self.root.winfo_y()
        w, h = self.root.winfo_width(), self.root.winfo_height()
        # Where the mouse sits relative to the grabbed corner, so the corner keeps that offset from the mouse.
        corner_x = x + w if grip.side == "right" else x
        self._resize = (grip.side, e.x_root - corner_x, e.y_root - (y + h), x, x + w, y)
        self._resize_mouse, self._resize_job = None, None
        # Fixed size while dragging: each step then sets size and position in one go (no wobble at the far edge).
        self.root.geometry(f"{w}x{h}+{x}+{y}")

    def do_resize(self, e):
        """Mouse moved: remember where, and redraw at most ~60 times a second with the latest position
        (re-laying out every pixel of movement makes the widget fall behind the mouse)."""
        if not self.resizing or self.reset_done:
            return
        self._resize_mouse = (e.x_root, e.y_root)
        if self._resize_job is None:
            self._resize_job = self.root.after(16, self.apply_resize)

    def apply_resize(self):
        """Pick the size whose dragged corner lands nearest the mouse. Width and height don't grow at the same
        rate (text shrinks slower than the widget), so this is worked out from the real size, not a fixed shape."""
        self._resize_job = None
        if not self.resizing or self.reset_done or self._resize_mouse is None:
            return
        side, off_x, off_y, left, right, top = self._resize
        mx, my = self._resize_mouse
        cx, cy = mx - off_x, my - off_y  # where the corner should go
        want_w = cx - left if side == "right" else right - cx
        want_h = cy - top
        s0 = self.scale
        w0, h0 = self.root.winfo_reqwidth(), self.root.winfo_reqheight()
        t0 = text_scale(s0)
        content = w0 > self.base_w * s0 + 1  # a long row is setting the width, not the size
        best, best_d = s0, None
        steps = int((SCALE_MAX - SCALE_MIN) / 0.002)
        for i in range(steps + 1):
            sc = SCALE_MIN + i * 0.002
            t = text_scale(sc) / t0
            w = max(self.base_w * sc, w0 * t) if content else self.base_w * sc
            d = (w - want_w) ** 2 + (h0 * t - want_h) ** 2
            if best_d is None or d < best_d:
                best, best_d = sc, d
        if round(self.base_w * best) == round(self.base_w * s0):
            return  # under a pixel: nothing to redraw
        self.set_size(best)
        self.root.update_idletasks()  # work out the new natural size (the window itself stays put for now)
        w, h = self.root.winfo_reqwidth(), self.root.winfo_reqheight()
        self._last_w = w  # so keep_on_screen doesn't shift it afterwards
        self.root.geometry(f"{w}x{h}+{left if side == 'right' else right - w}+{top}")  # size + position at once

    def end_resize(self, _e):
        if not self.resizing:
            return
        if self._resize_job is not None:  # catch up with the last mouse position
            self.root.after_cancel(self._resize_job)
            self.apply_resize()
        x, y = self.root.winfo_x(), self.root.winfo_y()
        self.root.geometry("")  # back to sizing itself from its contents (tabs, compact mode, ...)
        self.root.geometry(f"+{x}+{y}")
        self.resizing = False
        self.set_size(self.scale, save=True)
        self._last_w = self.root.winfo_reqwidth()
        if self.was_unlocked:  # back to how the padlock was before
            self.locked = False
            self.draw_locks()
        self.show_grips()

    def reset_size(self, grip):
        """Double-click a grip: back to the default size, keeping the same edge in place as dragging it does.
        (Runs during the second click's press; its release then restores the padlock as usual.)"""
        self.reset_done = True  # ignore mouse movement until that release
        left, top = self.root.winfo_x(), self.root.winfo_y()
        right = left + self.root.winfo_width()
        self.set_size(DEFAULT_SCALE, save=True)
        self.root.update_idletasks()
        self._last_w = w = self.root.winfo_reqwidth()
        h = self.root.winfo_reqheight()
        self.root.geometry(f"{w}x{h}+{right - w if grip.side == 'left' else left}+{top}")

    def start_drag(self, e):
        self._dx, self._dy = e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y()
        self._press_at, self._dragging = (e.x_root, e.y_root), False

    def drag(self, e):
        if self.locked:
            return  # padlock closed: position is fixed (tabs and buttons still work)
        if not getattr(self, "_dragging", True):
            # Dead zone: a click (e.g. on the padlock) with a pixel or two of hand movement shouldn't nudge it.
            px, py = self._press_at
            if abs(e.x_root - px) <= DRAG_DEADZONE and abs(e.y_root - py) <= DRAG_DEADZONE:
                return
            self._dragging = True
        self.root.geometry(f"+{e.x_root - self._dx}+{e.y_root - self._dy}")

    def end_drag(self, _e):
        if self.locked:
            return
        self.cfg["x"], self.cfg["y"] = self.root.winfo_x(), self.root.winfo_y()
        save_config(self.cfg)

    def toggle_topmost(self):
        self.topmost = not self.topmost
        self.root.attributes("-topmost", self.topmost)
        self.cfg["topmost"] = self.topmost
        save_config(self.cfg)
        if self.tray:
            self.tray.update_menu()

    def close(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
        if self.tray:
            self.tray.stop()
        self.root.destroy()

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    GpuWidget().run()
