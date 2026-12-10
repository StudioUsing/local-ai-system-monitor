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
| **System** | total power estimate, RAM (and speed), network, disk, active downloads |
| **GPU** | power, usage, temperature, video memory, FPS of the game in front, tokens/s |
| **CPU** | power, usage, clock, temperature |
| **AI** | loaded Ollama models with GPU/CPU split, context size and unload timer (✕ to unload), generation and prompt speed, context used, VRAM used by AI vs. everything else, your Ollama settings |

- **Compact mode:** one line instead of the full panel.
- **Click-through:** clicks pass through to your game; only the tabs and buttons stay clickable.
- **Hide** with Ctrl+Alt+G (see-through, one hint line stays). **Switch tabs** with Ctrl+Alt+T.
- **Padlock** to lock or unlock the position; opacity, always on top, run at startup.
- **Clear VRAM:** unload every Ollama model in one click.

## Download

Get it from **[Releases](../../releases)**:

- **Installer (recommended):** `LocalAISystemMonitor-x.y.z-Setup.exe` installs to Program Files, adds a Start menu shortcut, and can start with Windows. Uninstall from Settings → Apps.
- **Portable:** the `.zip`. Unzip it anywhere and run `LocalAISystemMonitor.exe`.

**Requirements:** Windows 10/11 (64-bit). The GPU tab needs an NVIDIA card for now; AMD and Intel support is planned. Ollama is optional (it enables the AI tab).

Windows asks once for admin permission. That starts a small helper for **FPS** (Intel PresentMon) and **CPU temperature** (LibreHardwareMonitor). Click "No" and everything else still works.

## Support

If it's useful to you, tips help fund new features like AMD GPU support: **[ko-fi.com/jeff829921](https://ko-fi.com/jeff829921)** ☕

## Building from source

1. Python 3.12: `python -m venv .venv` then `.venv\Scripts\pip install pyinstaller pystray pillow`
2. Put the third-party tools in `tools\` (they ship in the release zip but aren't stored in this repo):
   - `tools\PresentMon\PresentMon.exe`: the console app from [Intel PresentMon releases](https://github.com/GameTechDev/PresentMon/releases) (2.x)
   - `tools\LibreHardwareMonitor\`: [LibreHardwareMonitor releases](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases) (0.9.x). Keep the `LibreHardwareMonitor.config` from this repo, which limits its web feed to this PC (127.0.0.1).
3. `.venv\Scripts\python.exe build.py` creates `dist\LocalAISystemMonitor\` and the release zip.

`src\app.py` is the monitor; `src\helper.py` is the admin helper that runs PresentMon and LibreHardwareMonitor and exits when the app closes.

## License

MIT, © 2026 jeff829921. Bundled third-party software keeps its own license (PresentMon MIT, LibreHardwareMonitor MPL-2.0, pystray LGPL-3.0, Pillow, Python); see [`licenses/`](licenses/).

Not affiliated with NVIDIA, AMD, Intel, Meta or Ollama.
