"""Local AI / System Monitor - admin helper.

Started elevated by the main app (one UAC prompt). It:
- starts the bundled LibreHardwareMonitor (CPU temperature; web feed limited to this PC),
- runs the bundled Intel PresentMon and writes frames-per-second per program to <data>\\fps.json once a second,
- exits (stopping both) about 15 seconds after the main app closes.
"""
import argparse
import csv
import ctypes
import io
import json
import os
import subprocess
import sys
import threading
import time
from collections import Counter

APP_ID = "LocalAISystemMonitor"
FROZEN = getattr(sys, "frozen", False)
BASE_DIR = os.path.dirname(sys.executable if FROZEN else os.path.abspath(__file__))
TOOLS = os.path.join(BASE_DIR, "tools")
LHM_EXE = os.path.join(TOOLS, "LibreHardwareMonitor", "LibreHardwareMonitor.exe")
PM_EXE = os.path.join(TOOLS, "PresentMon", "PresentMon.exe")
NO_WINDOW = 0x08000000
SESSION = "LocalAISystemMonitorFPS"
kernel32 = ctypes.windll.kernel32

parser = argparse.ArgumentParser()
parser.add_argument("--data", default=os.path.join(os.environ.get("LOCALAPPDATA", BASE_DIR), APP_ID))
ARGS = parser.parse_args()
OUT_FILE = os.path.join(ARGS.data, "fps.json")

# Single instance.
_mutex = kernel32.CreateMutexW(None, False, f"Local\\{APP_ID}Helper")
if kernel32.GetLastError() == 183:
    sys.exit(0)


def process_running(image):
    out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {image}", "/NH"], capture_output=True,
                         text=True, creationflags=NO_WINDOW).stdout
    return image.lower() in out.lower()


def app_running():
    h = kernel32.OpenMutexW(0x00100000, False, f"Local\\{APP_ID}")  # SYNCHRONIZE
    if h:
        kernel32.CloseHandle(h)
        return True
    return kernel32.GetLastError() == 5


lhm_proc = None


def start_lhm():
    """Start our bundled LibreHardwareMonitor (hidden in the tray) unless one is already running."""
    global lhm_proc
    if os.path.isfile(LHM_EXE) and not process_running("LibreHardwareMonitor.exe"):
        lhm_proc = subprocess.Popen([LHM_EXE], cwd=os.path.dirname(LHM_EXE))


counts = Counter()  # (pid, app) -> presented frames in the current second
lock = threading.Lock()
pm_proc = None


def run_presentmon():
    """Keep PresentMon running; count one CSV row per presented frame."""
    global pm_proc
    while True:
        try:
            pm_proc = subprocess.Popen(
                [PM_EXE, "--output_stdout", "--no_console_stats", "--v1_metrics",
                 "--session_name", SESSION, "--stop_existing_session",
                 "--no_track_input", "--no_track_gpu", "--exclude", "dwm.exe"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
            stream = io.TextIOWrapper(pm_proc.stdout, encoding="utf-8", errors="replace")
            header = next(csv.reader([stream.readline()]))
            i_app, i_pid = header.index("Application"), header.index("ProcessID")
            for line in stream:
                row = line.split(",")
                if len(row) > max(i_app, i_pid):
                    with lock:
                        counts[(row[i_pid].strip(), row[i_app].strip())] += 1
            pm_proc.wait()
        except (OSError, ValueError, StopIteration):
            pass
        time.sleep(5)


def write_loop():
    os.makedirs(ARGS.data, exist_ok=True)
    tmp = OUT_FILE + ".tmp"
    last = time.monotonic()
    while True:
        time.sleep(1)
        now = time.monotonic()
        with lock:
            snap = dict(counts)
            counts.clear()
        secs = max(now - last, 0.001)
        last = now
        procs = [{"pid": int(pid), "app": app, "fps": round(n / secs, 1)}
                 for (pid, app), n in snap.items() if pid.isdigit()]
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"time": time.time(), "procs": procs}, f)
            os.replace(tmp, OUT_FILE)
        except OSError:
            pass


def main():
    start_lhm()
    if os.path.isfile(PM_EXE):
        threading.Thread(target=run_presentmon, daemon=True).start()
        threading.Thread(target=write_loop, daemon=True).start()
    grace_until = time.monotonic() + 60  # give the app time to start
    while True:
        time.sleep(5)
        if app_running():
            grace_until = time.monotonic() + 15
        elif time.monotonic() > grace_until:
            break
    if pm_proc and pm_proc.poll() is None:
        pm_proc.terminate()
    if os.path.isfile(PM_EXE):
        subprocess.run([PM_EXE, "--terminate_existing_session", "--session_name", SESSION],
                       capture_output=True, creationflags=NO_WINDOW)
    if lhm_proc and lhm_proc.poll() is None:
        lhm_proc.terminate()  # only stop the copy we started


if __name__ == "__main__":
    main()
