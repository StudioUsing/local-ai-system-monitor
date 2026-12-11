"""Build the app folder and the release zip.  Run:  .venv\\Scripts\\python.exe build.py"""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent
DIST = ROOT / "dist" / "LocalAISystemMonitor"
VERSION = "1.1.6"

subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "LocalAISystemMonitor.spec"],
               cwd=ROOT, check=True)

# Bundled tools and licenses go next to the programs (not inside _internal), so users can see them.
shutil.copytree(ROOT / "tools", DIST / "tools", dirs_exist_ok=True)
shutil.copytree(ROOT / "licenses", DIST / "licenses", dirs_exist_ok=True)
shutil.copy(ROOT / "README.txt", DIST / "README.txt")
shutil.copy(ROOT / "LICENSE", DIST / "licenses" / "LocalAISystemMonitor-MIT-LICENSE.txt")

zip_base = ROOT / "dist" / f"LocalAISystemMonitor-{VERSION}-win64"
shutil.make_archive(str(zip_base), "zip", DIST.parent, DIST.name)
size = sum(f.stat().st_size for f in DIST.rglob("*") if f.is_file()) / 2**20
print(f"\nBuilt {DIST}  ({size:.1f} MB)\nZip:  {zip_base}.zip  ({Path(str(zip_base) + '.zip').stat().st_size / 2**20:.1f} MB)")

# Installer (Inno Setup 6). Skipped with a note if ISCC.exe isn't installed.
iscc = next((p for p in [Path.home() / "AppData/Local/Programs/Inno Setup 6/ISCC.exe",
                         Path("C:/Program Files (x86)/Inno Setup 6/ISCC.exe"),
                         Path("C:/Program Files/Inno Setup 6/ISCC.exe")] if p.is_file()), None)
if iscc:
    subprocess.run([str(iscc), "/Q", f"/DAppVersion={VERSION}", "installer.iss"], cwd=ROOT, check=True)
    setup = ROOT / "dist" / f"LocalAISystemMonitor-{VERSION}-Setup.exe"
    print(f"Setup: {setup}  ({setup.stat().st_size / 2**20:.1f} MB)")
else:
    print("Setup: skipped (install Inno Setup 6 to build the installer)")
