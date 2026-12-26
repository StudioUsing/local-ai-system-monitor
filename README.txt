LOCAL AI / SYSTEM MONITOR  v1.1.7
=================================

A small always-on-top monitor for local AI and gaming:
  System tab  total power estimate, RAM (+ speed), network, disk (per drive), downloads (% done for
              Steam and Battle.net; browser downloads show speed)
  GPU tab     power, usage, temperature, video memory, FPS (game in front), tokens/s (Ollama)
  CPU tab     power, usage, clock, temperature
  A.I. tab    loaded Ollama models (GPU/CPU split, context, unload), speeds, VRAM split

Requirements: Windows 10/11 (64-bit).
GPU tab: NVIDIA, or AMD / Intel (beta) with the driver installed. On AMD and Intel, temperature
and power need the admin helper, and a row is left out if the card doesn't report it.
Ollama is optional (enables the A.I. tab, the tokens/s row and "Clear VRAM").

START
-----
Installer: run LocalAISystemMonitor-x.y.z-Setup.exe; it adds a Start menu shortcut and can start with Windows.
Portable zip: unzip this folder anywhere (e.g. Documents) and run LocalAISystemMonitor.exe.

Windows asks once for admin permission: that starts the helper for FPS and CPU temperature
(and GPU temperature / power on AMD and Intel).
Click "No" and everything else still works. You can turn it off in the menu.
The first time, LibreHardwareMonitor may offer to install its PawnIO driver (needed for CPU temperature).

USING IT
--------
  Ctrl+Alt+G   hide / show (hidden = see-through, only a small hint stays)
  Ctrl+Alt+T   switch tab (System / GPU / CPU / AI)
  Right-click the tabs or the tray icon for:
    Always on top, Run at startup, Compact mode, Click-through, Opacity,
    Clear VRAM (Ollama), FPS & CPU temperature, Check for updates, About / licenses

The monitor starts in the top-right corner. To move it, click the padlock next to the menu
button (it turns blue), drag the monitor, then click the padlock again to lock it.
To resize it, open the padlock and drag either bottom corner (double-click a corner for the
default size). It starts at the smallest size.
Click-through is on by default: clicks pass through to your game, and only the tabs,
padlock and menu button stay clickable.

UNINSTALL
---------
Installer: Settings > Apps > Local AI / System Monitor > Uninstall (removes settings and the startup entry too).
Portable zip: turn off "Run at startup" in the menu, close the app, and delete this folder.
Settings are in %LOCALAPPDATA%\LocalAISystemMonitor (safe to delete).

SUPPORT
-------
Local AI / System Monitor is free, with no ads and no tracking.
If it's useful to you, tips help fund new features:
  https://ko-fi.com/jeff829921

LICENSE
-------
Local AI / System Monitor: Copyright (c) 2026 jeff829921, MIT license
(licenses\LocalAISystemMonitor-MIT-LICENSE.txt).
Third-party software and licenses: see the "licenses" folder.
