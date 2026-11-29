"""More tools for Rexa: one-step app launching, desktop widgets, and walking her own picture around.

Registered with the same @tool decorator as tools.py / tools_plus.py (agent.py just imports this module).
Like the others these run on the agent worker thread; anything that touches Qt goes through widgets.GUI.call().
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import time

import win32gui

import tools
import tools_plus
from tools import CREATE_NO_WINDOW, STOP, tool

log = logging.getLogger("rexa.tools_extra")


# ----------------------------------------------------------------------------
# launch + wait in one step
# ----------------------------------------------------------------------------
_SCHEME = re.compile(r"^[a-z][a-z0-9+.\-]{2,}:", re.I)  # http:, ms-settings:, roblox-player: (but not C:\)


def _is_url(t: str) -> bool:
    return t.lower().startswith("www.") or bool(_SCHEME.match(t))


def _start_menu_launch(name: str):
    """Launch a Start menu app (Store apps included) by display name, using the cached app list."""
    low = name.lower().strip()
    if len(low) < 3:
        return None
    done = tools_plus._ps("Get-StartApps | ConvertTo-Json -Compress")
    try:
        data = json.loads(done.stdout or "[]")
    except json.JSONDecodeError:
        return None
    if isinstance(data, dict):
        data = [data]
    exact = [d for d in data if (d.get("Name") or "").lower() == low]
    starts = [d for d in data if (d.get("Name") or "").lower().startswith(low)]
    part = [d for d in data if low in (d.get("Name") or "").lower()]
    pick = (exact or starts or part or [None])[0]
    if pick is None:
        return None
    subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + pick["AppID"]], creationflags=CREATE_NO_WINDOW)
    return pick["Name"]


def _launch(t: str) -> str:
    """Try the quick ways first. Returns a short description of what was done."""
    try:
        os.startfile(t)
        return f"opened {t}"
    except OSError:
        pass
    exe = shutil.which(t)
    if exe:
        subprocess.Popen([exe], creationflags=CREATE_NO_WINDOW)
        return f"started {exe}"
    name = _start_menu_launch(t)
    if name:
        return f"launched Start menu app {name!r}"
    raise FileNotFoundError(f"couldn't find anything called {t!r} to open")


@tool("Open an app, game, file, folder or website and WAIT until its window is up, then focus it, all in ONE call "
      "(much faster and more reliable than open_app followed by polling). Use this for any 'open X'. If the app is "
      "already open it just focuses it. Waits up to 45 seconds by default, because games like Roblox take a while.",
      {"target": ("string", "app name, file/folder path or URL, e.g. 'roblox', 'notepad', 'https://example.com'"),
       "window": ("string", "optional: part of the window title or program name to wait for, if it differs from target"),
       "timeout": ("number", "seconds to wait for the window (default 45, max 90)")},
      ["target"], confirm=tools._confirm_launch)
def launch_and_wait(target, window="", timeout=45):
    t = str(target).strip().strip('"')
    if not t:
        return "error: nothing to open"
    is_path = os.path.exists(os.path.expandvars(os.path.expanduser(t)))
    want = str(window or "").strip()
    if not want:
        want = os.path.splitext(os.path.basename(t.rstrip("\\/")))[0] if is_path else t

    # websites and custom protocols: hand them to Windows and don't wait for a window
    if _is_url(t) and not window:
        _launch(t)
        return f"opened {t} (a website or link, so there is no window to wait for)"

    already = tools._find_window_lenient(want)
    if already and not is_path:
        tools._focus(already[0])
        return f"{already[1]!r} ({already[2]}, id {already[0]}) was already open, so I focused it"

    how = _launch(t)
    started = time.monotonic()
    limit = max(5.0, min(float(timeout or 45), 90.0))
    while time.monotonic() - started < limit:
        if STOP.is_set():
            return "stopped by the user"
        found = tools._find_window_lenient(want)
        if found:
            ok = tools._focus(found[0])
            secs = time.monotonic() - started
            note = "" if ok else " (Windows wouldn't let me take focus, so it may be behind other windows)"
            return f"ready: {how}; {found[1]!r} ({found[2]}, id {found[0]}) is open after {secs:.0f}s{note}"
        time.sleep(0.25)
    running = tools._running_procs(want)
    if running:
        return (f"{how}. {running} is running but no window has shown up after {limit:.0f}s, so it's probably still "
                "loading (or signing in). tell the user that instead of polling again")
    return (f"{how}, but no process or window matching {want!r} appeared after {limit:.0f}s. "
            "it may have failed to start, or its window has a different name: try list_windows once, "
            "or ask the user")


# ----------------------------------------------------------------------------
# widgets + moving herself (GUI thread via widgets.GUI)
# ----------------------------------------------------------------------------
def _gui(fn):
    import widgets

    if widgets.GUI is None or widgets.MANAGER is None:
        raise RuntimeError("the widget system isn't running")
    return widgets.GUI.call(lambda: fn(widgets.MANAGER))


_SPOTS = "top-left, top-right, bottom-left, bottom-right, center, left, right, top, bottom, random"


@tool("Put a widget on the desktop. kinds: stats (live CPU / RAM / disk / battery / network graph), clock, "
      "note (sticky note you can write on), timer (countdown), top (top running processes). The user can drag and "
      "resize them too. Returns the widget's id.",
      {"kind": ("string", "stats, clock, note, timer or top", ["stats", "clock", "note", "timer", "top"]),
       "position": ("string", f"optional spot: {_SPOTS}. default: a free spot on the right side"),
       "text": ("string", "for a note: what to write on it"),
       "minutes": ("number", "for a timer: length in minutes (it starts right away)"),
       "color": ("string", "purple, blue, green, amber, pink, red, white (or a hex like #ff8800)"),
       "title": ("string", "optional custom title")},
      ["kind"])
def widget_add(kind, position="", text="", minutes=None, color="", title=""):
    return _gui(lambda m: m.add(kind, position=position, text=text, minutes=minutes, color=color, title=title))


@tool("List the widgets on the desktop: id, kind, position, size, and the text of notes / state of timers.")
def widget_list():
    return _gui(lambda m: m.describe()) or "no widgets on the desktop"


@tool("Change, move or mess with a widget. 'widget' is its id from widget_list (or just its kind, like 'stats', "
      "if there's only one); use 'all' for shake, bounce, flash or scatter. Actions: move (position, or x and y in "
      "screen pixels), write (replace a note's text with value), append (add a line to a note), clear, color "
      "(value = color name), title (value), resize (width, height), start (timer; value = minutes, optional), pause, "
      "reset, shake, bounce, flash, scatter (throw all widgets to random spots), hide, show.",
      {"widget": ("string", "widget id, kind, or 'all'"),
       "action": ("string", "what to do",
                  ["move", "write", "append", "clear", "color", "title", "resize", "start", "pause", "reset",
                   "shake", "bounce", "flash", "scatter", "hide", "show"]),
       "value": ("string", "text, color, title or minutes, depending on the action"),
       "position": ("string", f"for move: {_SPOTS}"),
       "x": ("integer", "for move: screen x in pixels"),
       "y": ("integer", "for move: screen y in pixels"),
       "width": ("integer", "for resize"),
       "height": ("integer", "for resize")},
      ["widget", "action"])
def widget_change(widget, action, value="", position="", x=None, y=None, width=None, height=None):
    return _gui(lambda m: m.change(widget, action, value=value, position=position, x=x, y=y, width=width, height=height))


@tool("Remove a widget from the desktop by id (or kind). Use widget='all' to clear every widget.",
      {"widget": ("string", "widget id, kind, or 'all'")}, ["widget"])
def widget_remove(widget):
    return _gui(lambda m: m.remove(widget))


@tool("Walk your OWN picture (the avatar the user sees on the desktop) to another spot on the screen. "
      f"where: {_SPOTS}, or 'window:<name>' to perch on top of a window's title bar. Or give x and y in screen pixels. "
      "Use it when the user asks you to move, to get out of the way, or to come over to something.",
      {"where": ("string", f"{_SPOTS}, or window:<name>"),
       "x": ("integer", "screen x in pixels (use with y)"),
       "y": ("integer", "screen y in pixels (use with x)")})
def move_self(where="", x=None, y=None):
    rect = None
    w = str(where or "").strip()
    if w.lower().startswith("window:"):
        hwnd = tools._resolve(w.split(":", 1)[1].strip())
        rect = win32gui.GetWindowRect(hwnd)
        w = ""
    return _gui(lambda m: m.move_avatar(where=w, x=x, y=y, rect=rect))
