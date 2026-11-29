# Rexa Desktop

Rexa as a tray-icon assistant for your Windows laptop. Type or talk to her, optional voice replies,
no console window. She can list/move/snap/close windows, open apps, click UI elements by name,
type, press shortcuts, look at the screen, work with files, manage processes, control volume and
brightness, search and download from the web, and run shell/PowerShell commands (with approval).

## Setup

```
pip install -r requirements.txt
```

Then double-click `rexa.pyw` (or run `pythonw rexa.pyw`). The first launch asks for your Groq API
key once and stores it in the Windows Credential Manager. (If you set a `GROQ_API_KEY` environment
variable it uses that instead.)

Use `python rexa.pyw` instead if you want to see a console while debugging.

## The window

Open it from the tray (or right-click her > Open full chat window). **Home** is a banner plus rows of big tiles:
quick actions (what's on screen, system check, tidy windows, ...), one-click desktop widgets, and switches for voice,
microphone, chatter and so on. Tiles lift and glow on hover, and work with Tab + Enter too. **Chat** is the
conversation; the ask bar at the bottom works on both tabs.

## Her picture (avatar)

Rexa lives on your desktop as a draggable picture.

- **Click** her for the quick chat bubble: type a short message, her answer shows in the same bubble
  (the arrow button in it opens the full chat window; Esc closes it). **Drag** her anywhere (she remembers the spot).
- **Right-click** her to change the image, pick a shape (circle, rounded square, squircle, square,
  diamond, hexagon, star, heart), resize her, open settings, stop everything, or hide her.
- **Settings...** (tray menu, right-click menu, or `/settings`) has a live preview plus size, opacity,
  border and border color, always-on-top, and click-through-while-working.
- Her picture is copied into `%APPDATA%\RexaDesktop\`, so moving or deleting the original is fine.
  The same picture, in the same shape, is used for the tray icon.
- While she works, her picture pulses with an amber ring and (by default) clicks pass through it so
  she never blocks herself. `/avatar show|hide|reset` brings her back if you lose her.

## What she can do (73 tools)

- **Windows and apps** (`tools.py`): list, focus, move/resize, snap, minimize/maximize, close, open apps/files/URLs.
- **Smart finding and closing** (`tools_plus.py`): `find_anything` searches app windows, browser tabs and
  processes at once; `close_by_name` knows the difference between the Claude app and a Claude tab;
  `list/switch/close_browser_tab` work through UI Automation, no browser extension needed;
  `list_start_apps` / `launch_start_app` for Store apps.
- **UI control**: click/type/read by element name, hover, toggle, expand, select, wait for windows/elements.
- **Mouse and keyboard**: click, drag, scroll (also sideways), press/hold keys, paste, media and volume keys, exact `set_volume`.
- **Eyes**: look at the whole screen, one window, or find something in a window by description; save screenshots.
- **Files**: list, read, write, find, copy, move, rename, delete (Recycle Bin only), reveal in Explorer.
- **System**: CPU/RAM/disk/battery, processes (list/kill), brightness, lock, sleep/restart/shutdown, PowerShell.
- **Web**: `web_search`, `fetch_url` (public sites only, redirects checked), `download_file`.

## Widgets, wandering and chatter

- **Desktop widgets**: live system stats (CPU graph, RAM, disk, battery, network), clock, sticky note, timer,
  top processes. Add them from the tray menu > Widgets, Settings, `/widget add stats`, or just ask her
  ("put a stats widget top right", "start a 10 minute timer", "write 'buy milk' on my note").
  Drag them anywhere, resize from the bottom-right corner, right-click for color / close. She can move, recolor,
  write on, start, shake, bounce and scatter them too. They're remembered between runs.
- **She can move**: ask her ("get out of the way", "go sit on my chrome window"), drag her, or turn on
  **Wander on her own** (right-click her, tray menu, `/wander on`).
- **Random chatter**: every few minutes (Settings > "About every N min") she says something unprompted in a
  speech bubble next to her picture, in her current personality. `/chatter off` to silence, `/chatter now` to test.
- **Screen opinions** (off by default): `/screentalk on` lets her glance at your screen every so often and comment on it.
  This sends a downscaled screenshot to your Groq vision model. She skips windows that look like logins, banking,
  password managers or private browsing, and never does it while working on a task. `/screentalk now` triggers one.
- **Speed**: `/speed fast|balanced|smart` sets how hard she thinks per step (fast is the default).
  Opening apps now uses `launch_and_wait` (launch, wait for the window and focus it in one call).

## Using her

- **Tray icon**: click to open/hide the chat. Right-click for Voice replies, Stop everything, Quit.
- **Ctrl+Alt+Shift+R** opens the quick chat from anywhere. **Ctrl+Alt+Shift+X** is the kill switch: stops whatever
  she's doing and cuts the voice. **Ctrl+Alt+Shift+M** starts/stops the microphone. Slamming the mouse into a screen
  corner also aborts.
- Hotkeys use the Windows RegisterHotKey API (no keyboard hook), so they don't fight with Windows shortcuts. If a combo
  is already taken she tells you and leaves that one off. Change or blank them in Settings > Global hotkeys.
- **Microphone** (off by default): turn it on in Settings or with `/mic on`. Then use the mic button (quick bubble or
  chat window) or the mic hotkey. She records only then, stops when you stop talking, and sends that one clip to
  Groq Whisper (`stt_model`, `stt_language` in settings.json) to turn it into text. Nothing is kept on disk.
- While she works, the chat window hides itself so it can't block her clicks (`/hide off` to change).
- Type `/help` for commands: `/tts on|off`, `/voice`, `/personality`, `/persona`, `/clear`, `/stop`,
  `/settings`, `/avatar`, `/mic`, `/model`, `/visionmodel`, `/models`, `/key`, `/logs`, `/quit`.

Things to try:
- "put chrome on the left half and notepad on the right half"
- "close everything except spotify"
- "open settings and go to bluetooth"
- "what's in my downloads folder"

## Safety

She asks for your approval (a pop-up) before: running shell or PowerShell commands, writing, copying, moving or
deleting files, downloading files, force-quitting programs, locking/sleeping/shutting down, launching scripts
or programs from a path, using shortcuts with the Windows key, reading files that look like they hold
secrets, closing a window that looks like it has unsaved changes, and typing while the active window
looks like a login or payment page. If you deny something she's told not to work around it.

Text she reads on screen or in files is treated as data, not instructions, but no AI is perfectly
immune to prompt injection, so keep the approval prompts on and don't point her at untrusted pages
while she's logged in to anything important.

Logs live in `%APPDATA%\RexaDesktop\`: `actions.log` is every tool call she made, `rexa.log` has errors.

## Settings

`%APPDATA%\RexaDesktop\settings.json` (created on first run). Handy ones: `model`, `vision_model`,
`reasoning_effort`, `max_steps`, `hotkey`, `kill_hotkey`, `allow_shell` (set false to remove
`run_command` and `run_powershell` entirely), and the `avatar_*` options (most of which are also in the Settings window).

## Start with Windows

Press Win+R, type `shell:startup`, and drop a shortcut to `rexa.pyw` in that folder.

## Optional: standalone exe

`build.bat` builds `dist\Rexa\Rexa.exe` with PyInstaller (it installs `requirements.txt`, shows any error and
keeps the window open). Running the `.pyw` directly is the better-tested route.

## Known limits

- **Vision is the weakest part.** `find_on_screen` asks a vision model for coordinates, which is
  approximate. She prefers window tools and named UI elements and only falls back to this.
- Apps that hide their UI from accessibility (many games, some Electron apps) only work through
  keyboard shortcuts or screenshots.
- She can't interact with windows of programs running as administrator unless Rexa is also run as admin.
- Groq's model lineup changes. If a model stops working, `/models` lists what your key can use and
  `/model` / `/visionmodel` switch it.



  ## Her Relationship interest

  -its just a blade of grass
  - 🦗
