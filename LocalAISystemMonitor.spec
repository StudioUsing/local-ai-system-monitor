# PyInstaller build: one folder, two programs sharing the same Python runtime.
#   LocalAISystemMonitor.exe        - the monitor (normal user rights)
#   LocalAISystemMonitorHelper.exe  - FPS + CPU temperature helper (asks for admin)
# Build:  .venv\Scripts\python.exe build.py
ICON = "assets/icon.ico"

app_a = Analysis(["src/app.py"], excludes=["numpy", "matplotlib", "PyQt5", "PySide6", "IPython"])
helper_a = Analysis(["src/helper.py"], excludes=["numpy", "matplotlib", "PyQt5", "PySide6", "IPython",
                                                  "tkinter", "PIL", "pystray"])

app_exe = EXE(PYZ(app_a.pure), app_a.scripts, [], exclude_binaries=True,
              name="LocalAISystemMonitor", icon=ICON, console=False,
              version="version_info.txt")
helper_exe = EXE(PYZ(helper_a.pure), helper_a.scripts, [], exclude_binaries=True,
                 name="LocalAISystemMonitorHelper", icon=ICON, console=False, uac_admin=True,
                 version="version_info.txt")

COLLECT(app_exe, app_a.binaries, app_a.datas,
        helper_exe, helper_a.binaries, helper_a.datas,
        name="LocalAISystemMonitor")
