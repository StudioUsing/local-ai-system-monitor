# Local AI / System Monitor

A small, always-on-top Windows monitor for **local AI and gaming**: see your loaded Ollama models, tokens per second, GPU, CPU and FPS at a glance, without alt-tabbing.

Free and open source (MIT). No ads, no tracking, no account.

<p>
  <img src="assets/screenshots/4-ai-tab.png" alt="AI tab: loaded Ollama models, speeds, context and VRAM" width="400">
</p>

<p>
  <img src="assets/screenshots/1-system-tab.png" alt="System tab" width="260">
  <img src="assets/screenshots/2-gpu-tab.png" alt="GPU tab" width="260">
  <img src="assets/screenshots/3-cpu-tab.png" alt="CPU tab" width="260">
</p>

Compact mode (one line) and hidden mode (Ctrl+Alt+G):

<p>
  <img src="assets/screenshots/5-compact.png" alt="Compact mode" height="31">
  &nbsp;&nbsp;
  <img src="assets/screenshots/6-hidden.png" alt="Hidden mode" height="31">
</p>

## What it shows

| Tab | |
|---|---|
| **System** | total power estimate, RAM (and speed), network, disk (per drive), active downloads (% done for Steam and Battle.net; browsers show speed) |
| **GPU** | power, usage, temperature, video memory, FPS of the game in front, tokens/s |
| **CPU** | power, usage, clock, temperature |
| **AI** | loaded Ollama models with GPU/CPU split, context size and unload timer (✕ to unload), generation and prompt speed, context used, VRAM used by AI vs. everything else, your Ollama settings |

- **Compact mode:** one line instead of the full panel.
- **Click-through:** clicks pass through to your game; only the tabs and buttons stay clickable.
- **Hide** with Ctrl+Alt+G (see-through, one hint line stays). **Switch tabs** with Ctrl+Alt+T.
- **Padlock** to lock or unlock the position; opacity, always on top, run at startup.
- **Resize:** open the padlock and drag either bottom corner to make the whole monitor smaller or bigger (double-click a corner for the default size). It starts at the smallest size.
- **Check for updates** (menu): tells you if a newer version is out and, for the installed version, downloads it, verifies it and installs it in one click.
- **Clear VRAM:** unload every Ollama model in one click (⏏ on the A.I. tab's VRAM row, or the menu) to free your graphics card for gaming.

## Download

Get it from **[Releases](../../releases)**:

- **Installer (recommended):** `LocalAISystemMonitor-x.y.z-Setup.exe` installs to Program Files, adds a Start menu shortcut, and can start with Windows. Uninstall from Settings → Apps.
- **Portable:** the `.zip`. Unzip it anywhere and run `LocalAISystemMonitor.exe`.

**Requirements:** Windows 10/11 (64-bit). The GPU tab works with NVIDIA cards, and with AMD and Intel graphics as a **beta**: usage and video memory come from Windows itself, temperature and power need the admin helper, and a row is left out if the card doesn't report it. So far the beta has been tested on one AMD GPU (Steam Deck); [reports](../../issues) from other cards are welcome. Ollama is optional (it enables the A.I. tab).

Windows asks once for admin permission. That starts a small helper for **FPS** (Intel PresentMon) and **CPU temperature** (LibreHardwareMonitor; also GPU temperature and power on AMD and Intel). Click "No" and everything else still works.

## Support

If it's useful to you, tips help fund new features: **[ko-fi.com/jeff829921](https://ko-fi.com/jeff829921)** ☕

## Building from source

Every release is built from this repository by [GitHub Actions](.github/workflows/build.yml) on a clean Windows machine. To build it yourself:

1. Python 3.12: `python -m venv .venv` then `.venv\Scripts\pip install -r requirements-build.txt`
2. `.venv\Scripts\python.exe fetch_tools.py` downloads the bundled third-party tools into `tools\` and checks their SHA-256 fingerprints: [Intel PresentMon](https://github.com/GameTechDev/PresentMon) 2.6.1 and [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) 0.9.6. The repo's `LibreHardwareMonitor.config` limits LibreHardwareMonitor's web feed to this PC (127.0.0.1).
3. Optional, for the installer: [Inno Setup 6](https://jrsoftware.org/isinfo.php).
4. `.venv\Scripts\python.exe build.py` creates `dist\LocalAISystemMonitor\`, the portable zip and (with Inno Setup) the installer.

`src\app.py` is the monitor; `src\helper.py` is the admin helper that runs PresentMon and LibreHardwareMonitor and exits when the app closes.

## Code signing policy

Free code signing provided by [SignPath.io](https://about.signpath.io/), certificate by [SignPath Foundation](https://signpath.org/).

- Only files built from this repository by its GitHub Actions workflow are signed. Bundled third-party programs (PresentMon, LibreHardwareMonitor) keep their publishers' own signatures or none.
- Committers and reviewers: [StudioUsing](https://github.com/StudioUsing)
- Approvers: [StudioUsing](https://github.com/StudioUsing)

## Privacy

This program will not transfer any information to other networked systems unless specifically requested by the user or the person installing or operating it.

Everything it shows is read on your own PC: `nvidia-smi`, Windows performance counters, the local feeds of Ollama and LibreHardwareMonitor at 127.0.0.1, and for the Downloads row the sizes of unfinished downloads in your Downloads folder plus Steam's and Battle.net's own download logs. It never opens your browser's data (history, cookies, passwords). There is no telemetry and no account, and no automatic update check: **Check for updates** in the menu contacts GitHub only when you click it. Links (Ko-fi, GitHub) open in your browser only when you click them.

## License

MIT, © 2026 jeff829921. Bundled third-party software keeps its own license (PresentMon MIT, LibreHardwareMonitor MPL-2.0, pystray LGPL-3.0, Pillow, Python); see [`licenses/`](licenses/).

Not affiliated with NVIDIA, AMD, Intel, Meta or Ollama.
