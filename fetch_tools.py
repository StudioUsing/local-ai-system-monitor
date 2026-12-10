"""Download the bundled third-party tools into tools\\ and check their SHA-256 fingerprints.

    python fetch_tools.py

Used by the GitHub Actions build and for local builds. Versions are pinned: a file whose fingerprint doesn't match
stops the build. Standard library only.
"""
import hashlib
import io
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).parent
TOOLS = ROOT / "tools"

PRESENTMON_URL = "https://github.com/GameTechDev/PresentMon/releases/download/v2.6.1/PresentMon-2.6.1-x64.exe"
PRESENTMON_SHA256 = "809c339627136cb618b1c702a330045614d90bed42a9a4c74f0d817d8142845a"

LHM_URL = "https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases/download/v0.9.6/LibreHardwareMonitor.zip"
LHM_SHA256 = "086d9f1b5a99e643edc2cfaaac16051685b551e4c5ac0b32a57c58c0e529c001"


def download(url, sha256):
    print("Downloading", url)
    req = urllib.request.Request(url, headers={"User-Agent": "local-ai-system-monitor-build"})
    with urllib.request.urlopen(req, timeout=120) as r:
        data = r.read()
    got = hashlib.sha256(data).hexdigest()
    if got != sha256:
        sys.exit("SHA-256 mismatch for {}\n  expected {}\n  got      {}".format(url, sha256, got))
    return data


def main():
    pm_dir = TOOLS / "PresentMon"
    pm_dir.mkdir(parents=True, exist_ok=True)
    (pm_dir / "PresentMon.exe").write_bytes(download(PRESENTMON_URL, PRESENTMON_SHA256))

    lhm_dir = TOOLS / "LibreHardwareMonitor"
    lhm_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(download(LHM_URL, LHM_SHA256))) as z:
        for info in z.infolist():
            name = info.filename.replace("\\", "/")
            if info.is_dir() or name.endswith((".pdb", ".xml")):  # debug symbols / API docs aren't needed
                continue
            if name == "LibreHardwareMonitor.config":  # keep this repo's config (web feed limited to 127.0.0.1)
                continue
            dest = (lhm_dir / name).resolve()
            if lhm_dir.resolve() not in dest.parents:
                sys.exit("unsafe path in zip: " + name)
            dest.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, open(dest, "wb") as out:
                shutil.copyfileobj(src, out)
    if not (lhm_dir / "LibreHardwareMonitor.config").is_file():
        sys.exit("tools/LibreHardwareMonitor/LibreHardwareMonitor.config is missing (it comes from this repo)")
    print("Tools ready in", TOOLS)


if __name__ == "__main__":
    main()
