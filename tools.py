"""Everything Rexa can DO on the laptop.

Each @tool function is shown to the model as a callable tool. Tools that are risky either
carry a `confirm` rule (a fixed reason string, or a function that returns a reason / None);
the agent turns that into an approval pop-up for the user before the tool runs.

IMPORTANT: every tool runs on the single agent worker thread. UI Automation (pywinauto)
is COM based and must always be used from the same thread, so don't call these from the GUI.
"""
from __future__ import annotations

import base64
import ctypes
import inspect
import io
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

import mss
import psutil
import pyautogui
import win32api
import win32clipboard
import win32con
import win32gui
import win32process
from PIL import Image

log = logging.getLogger("rexa.tools")

pyautogui.FAILSAFE = True   # slam the mouse into a screen corner to abort
pyautogui.PAUSE = 0.05

STOP = threading.Event()    # set by the Stop button / kill hotkey
OWN_PID = os.getpid()
MAX_RESULT = 4000
CREATE_NO_WINDOW = 0x08000000


class _Ctx:
    client = None
    settings = None


CTX = _Ctx()


def configure(client, settings):
    CTX.client = client
    CTX.settings = settings


# ----------------------------------------------------------------------------
# tool registry
# ----------------------------------------------------------------------------
@dataclass
class Tool:
    fn: Callable
    schema: dict
    confirm: Any = None  # None | str (always ask, with this reason) | callable(args) -> Optional[str]


TOOLS: dict[str, Tool] = {}


def tool(description, params=None, required=(), confirm=None):
    def deco(fn):
        props = {}
        for pname, spec in (params or {}).items():
            p = {"type": spec[0], "description": spec[1]}
            if len(spec) > 2:
                p["enum"] = list(spec[2])
            props[pname] = p
        TOOLS[fn.__name__] = Tool(
            fn,
            {
                "type": "function",
                "function": {
                    "name": fn.__name__,
                    "description": description,
                    "parameters": {"type": "object", "properties": props, "required": list(required)},
                },
            },
            confirm,
        )
        return fn

    return deco


SHELL_TOOLS = {"run_command"}  # removed from the model's tool list when allow_shell is off (tools_plus adds more)


def tool_schemas(allow_shell: bool = True):
    return [t.schema for n, t in TOOLS.items() if allow_shell or n not in SHELL_TOOLS]


def confirm_reason(name: str, args: dict) -> Optional[str]:
    """Why the user must approve this call, or None if it can just run."""
    t = TOOLS.get(name)
    if t is None or t.confirm is None:
        return None
    if isinstance(t.confirm, str):
        return t.confirm
    try:
        return t.confirm(args)
    except Exception:
        return "I couldn't check whether this action is safe"


def _fmt(out) -> str:
    if out is None:
        out = "ok"
    text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False, default=str)
    if len(text) > MAX_RESULT:
        text = text[:MAX_RESULT] + f"\n...[cut, {len(text) - MAX_RESULT} more characters]"
    return text


def execute(name: str, args: dict) -> str:
    """Run one tool and always return a string (errors included) for the model to read."""
    t = TOOLS.get(name)
    if t is None:
        return f"error: there is no tool named {name}"
    if STOP.is_set():
        return "error: stopped by the user"
    params = inspect.signature(t.fn).parameters
    clean = {k: v for k, v in (args or {}).items() if k in params}
    try:
        return _fmt(t.fn(**clean))
    except pyautogui.FailSafeException:
        STOP.set()
        return "error: the mouse hit a screen corner, which is the emergency stop. everything halted."
    except TypeError as e:
        return f"error: bad arguments for {name}: {e}"
    except Exception as e:
        log.exception("tool %s failed", name)
        return f"error: {type(e).__name__}: {e}"


# ----------------------------------------------------------------------------
# window helpers
# ----------------------------------------------------------------------------
def _cloaked(hwnd) -> bool:
    """True for windows Windows keeps 'visible' but hides (suspended UWP apps, other desktops)."""
    flag = ctypes.c_int(0)
    try:
        ctypes.windll.dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd), 14, ctypes.byref(flag), ctypes.sizeof(flag)
        )
    except Exception:
        return False
    return flag.value != 0


_PROC_CACHE: dict = {}  # pid -> (when, exe name): psutil.Process() per window per call was a big slowdown


def _proc(hwnd):
    try:
        pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        hit = _PROC_CACHE.get(pid)
        now = time.monotonic()
        if hit and now - hit[0] < 30:
            return pid, hit[1]
        name = psutil.Process(pid).name()
        if len(_PROC_CACHE) > 400:
            _PROC_CACHE.clear()
        _PROC_CACHE[pid] = (now, name)
        return pid, name
    except Exception:
        return 0, ""


def _title(hwnd) -> str:
    try:
        return win32gui.GetWindowText(hwnd)
    except Exception:
        return ""


def _list_windows(include_own: bool = False) -> list[dict]:
    fg = win32gui.GetForegroundWindow()
    out: list[dict] = []

    def cb(hwnd, _):
        try:
            if not win32gui.IsWindowVisible(hwnd):
                return True
            title = win32gui.GetWindowText(hwnd).strip()
            if not title or title == "Program Manager":
                return True
            ex = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            if (ex & win32con.WS_EX_TOOLWINDOW) and not (ex & win32con.WS_EX_APPWINDOW):
                return True
            if _cloaked(hwnd):
                return True
            pid, app = _proc(hwnd)
            if pid == OWN_PID and not include_own:
                return True
            if win32gui.IsIconic(hwnd):
                state, box = "minimized", (None, None, None, None)
            else:
                l, t, r, b = win32gui.GetWindowRect(hwnd)
                state = "maximized" if win32gui.IsZoomed(hwnd) else "normal"
                box = (l, t, r - l, b - t)
            out.append(
                {
                    "id": hwnd, "title": title[:120], "app": app, "state": state,
                    "x": box[0], "y": box[1], "width": box[2], "height": box[3],
                    "active": hwnd == fg,
                }
            )
        except Exception:
            pass
        return True

    win32gui.EnumWindows(cb, None)
    return out


def _resolve(spec) -> int:
    """Window id, exact title, part of a title, or program name -> hwnd."""
    s = str(spec).strip()
    if re.fullmatch(r"-?\d+", s):
        h = int(s)
        if win32gui.IsWindow(h):
            return h
    wins = _list_windows()
    low = s.lower()
    for w in wins:
        if w["title"].lower() == low:
            return w["id"]
    for w in wins:
        if low in w["title"].lower():
            return w["id"]
    for w in wins:
        app = w["app"].lower()
        if low == app or low == app.removesuffix(".exe") or (len(low) > 2 and low in app):
            return w["id"]
    raise ValueError(f"no open window matches {spec!r}. call list_windows to see what is open")


def _find_window_lenient(query: str):
    """Find a top-level window by title or program name WITHOUT the strict filters _list_windows uses
    (tool-window styles etc.), so launchers and games are found as soon as they show up.
    Returns (hwnd, title, app) or None."""
    low = str(query).strip().lower()
    if not low:
        return None
    best = None

    def cb(hwnd, _):
        nonlocal best
        try:
            if not win32gui.IsWindowVisible(hwnd):
                return True
            title = win32gui.GetWindowText(hwnd).strip()
            if not title or title == "Program Manager" or _cloaked(hwnd):
                return True
            pid, app = _proc(hwnd)
            if pid == OWN_PID:
                return True
            stem, tl, score = app.lower().removesuffix(".exe"), title.lower(), 0
            if tl == low:
                score = 4
            elif tl.startswith(low):
                score = 3
            elif low in tl:
                score = 2
            elif len(low) > 2 and (low == stem or low in stem):
                score = 2
            if not score:
                return True
            l, t, r, b = win32gui.GetWindowRect(hwnd)
            area = max(0, r - l) * max(0, b - t)
            key = (score, area > 10000, area)
            if best is None or key > best[0]:
                best = (key, hwnd, title, app)
        except Exception:
            pass
        return True

    win32gui.EnumWindows(cb, None)
    return None if best is None else (best[1], best[2], best[3])


def _running_procs(query: str) -> list:
    """Names of running programs whose name contains the query (to tell 'still loading' from 'not running')."""
    low = str(query).strip().lower()
    if len(low) < 3:
        return []
    names = set()
    for p in psutil.process_iter(["name", "pid"]):
        try:
            if low in (p.info["name"] or "").lower() and p.info["pid"] != OWN_PID:
                names.add(p.info["name"])
        except Exception:
            continue
    return sorted(names)[:5]


def _focus(hwnd) -> bool:
    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    try:
        win32gui.SetForegroundWindow(hwnd)
    except Exception:
        # Windows blocks focus stealing; borrowing the foreground thread's input state gets around it
        try:
            fg = win32gui.GetForegroundWindow()
            fg_tid = win32process.GetWindowThreadProcessId(fg)[0]
            me = win32api.GetCurrentThreadId()
            win32process.AttachThreadInput(me, fg_tid, True)
            try:
                win32gui.BringWindowToTop(hwnd)
                win32gui.SetForegroundWindow(hwnd)
            finally:
                win32process.AttachThreadInput(me, fg_tid, False)
        except Exception:
            pass
    time.sleep(0.15)
    return win32gui.GetForegroundWindow() == hwnd


def _foreground_title() -> str:
    return _title(win32gui.GetForegroundWindow())


# ----------------------------------------------------------------------------
# window tools
# ----------------------------------------------------------------------------
@tool("List the visible app windows: id, title, program, state, position/size and which one is active. "
      "Call this first to see what is open. (Rexa's own chat window is left out.)")
def list_windows():
    return _list_windows()


_W = {"window": ("string", "window id from list_windows, or part of its title or program name")}


@tool("Bring a window to the front and give it keyboard focus (restores it if minimized).", _W, ["window"])
def focus_window(window):
    hwnd = _resolve(window)
    ok = _focus(hwnd)
    name = _title(hwnd)
    return f"focused {name!r}" if ok else f"tried to focus {name!r} but Windows kept another window in front"


@tool("Move and/or resize a window. Give only the values you want to change (pixels, screen coordinates).",
      {**_W,
       "x": ("integer", "new left edge"), "y": ("integer", "new top edge"),
       "width": ("integer", "new width"), "height": ("integer", "new height")},
      ["window"])
def move_resize_window(window, x=None, y=None, width=None, height=None):
    hwnd = _resolve(window)
    if win32gui.IsIconic(hwnd) or win32gui.IsZoomed(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        time.sleep(0.15)
    l, t, r, b = win32gui.GetWindowRect(hwnd)
    nx = int(x) if x is not None else l
    ny = int(y) if y is not None else t
    nw = int(width) if width is not None else r - l
    nh = int(height) if height is not None else b - t
    win32gui.SetWindowPos(hwnd, 0, nx, ny, nw, nh, win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE)
    return f"{_title(hwnd)!r} is now at x={nx} y={ny} {nw}x{nh}"


_POSITIONS = ["left", "right", "top", "bottom", "top_left", "top_right",
              "bottom_left", "bottom_right", "center", "full"]


@tool("Snap a window to part of the screen it is on (halves, quarters, centered, or full screen).",
      {**_W, "position": ("string", "where to put it", _POSITIONS)}, ["window", "position"])
def snap_window(window, position):
    hwnd = _resolve(window)
    if position == "full":
        win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)
        return f"{_title(hwnd)!r} maximized"
    if win32gui.IsIconic(hwnd) or win32gui.IsZoomed(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        time.sleep(0.15)
    mon = win32api.MonitorFromWindow(hwnd, win32con.MONITOR_DEFAULTTONEAREST)
    l, t, r, b = win32api.GetMonitorInfo(mon)["Work"]
    w, h = r - l, b - t
    hw, hh = w // 2, h // 2
    boxes = {
        "left": (l, t, hw, h), "right": (l + hw, t, w - hw, h),
        "top": (l, t, w, hh), "bottom": (l, t + hh, w, h - hh),
        "top_left": (l, t, hw, hh), "top_right": (l + hw, t, w - hw, hh),
        "bottom_left": (l, t + hh, hw, h - hh), "bottom_right": (l + hw, t + hh, w - hw, h - hh),
        "center": (l + w // 5, t + h // 5, w * 3 // 5, h * 3 // 5),
    }
    if position not in boxes:
        return f"error: position must be one of {_POSITIONS}"
    x, y, bw, bh = boxes[position]
    win32gui.SetWindowPos(hwnd, 0, x, y, bw, bh, win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE)
    return f"snapped {_title(hwnd)!r} to {position}"


@tool("Minimize, maximize or restore a window.",
      {**_W, "state": ("string", "what to do", ["minimize", "maximize", "restore"])}, ["window", "state"])
def set_window_state(window, state):
    hwnd = _resolve(window)
    flag = {"minimize": win32con.SW_MINIMIZE, "maximize": win32con.SW_MAXIMIZE, "restore": win32con.SW_RESTORE}.get(state)
    if flag is None:
        return "error: state must be minimize, maximize or restore"
    win32gui.ShowWindow(hwnd, flag)
    return f"{_title(hwnd)!r}: {state}"


def _confirm_close(args):
    try:
        title = _title(_resolve(args.get("window", "")))
    except Exception:
        return None
    t = title.strip().lower()
    if t.startswith("*") or t.endswith("*") or "unsaved" in t or "\u25cf" in t:
        return f"'{title}' looks like it has unsaved changes"
    return None


@tool("Close a window politely (like clicking its X, so apps can still ask about unsaved work).",
      _W, ["window"], confirm=_confirm_close)
def close_window(window):
    hwnd = _resolve(window)
    name = _title(hwnd)
    win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
    return f"asked {name!r} to close (if it's still open, it is probably asking about unsaved work)"


# ----------------------------------------------------------------------------
# launching things
# ----------------------------------------------------------------------------
_RISKY_EXT = {".bat", ".cmd", ".ps1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".msi", ".scr",
              ".com", ".hta", ".jar", ".reg", ".lnk", ".pif"}


def _confirm_launch(args):
    target = str(args.get("target", "")).strip().strip('"')
    ext = os.path.splitext(target)[1].lower()
    has_path = ("\\" in target) or ("/" in target and not target.lower().startswith(("http:", "https:")))
    if ext in _RISKY_EXT or (ext == ".exe" and has_path):
        return f"launch the program or script '{target}'"
    return None


@tool("Open an app, file, folder or website. Examples: 'notepad', 'chrome', 'calc', 'C:\\\\Users\\\\me\\\\Pictures', "
      "'https://example.com', 'ms-settings:'. If the name isn't found it tries Start menu search.",
      {"target": ("string", "app name, file/folder path or URL")}, ["target"], confirm=_confirm_launch)
def open_app(target):
    t = str(target).strip().strip('"')
    if not t:
        return "error: nothing to open"
    try:
        os.startfile(t)
        time.sleep(0.3)
        return f"opened {t}. call list_windows to confirm it appeared"
    except OSError:
        pass
    exe = shutil.which(t)
    if exe:
        subprocess.Popen([exe], creationflags=CREATE_NO_WINDOW)
        time.sleep(0.3)
        return f"started {exe}"
    # last resort: type it into the Start menu like a person would (finds Store apps too)
    pyautogui.press("win")
    time.sleep(0.7)
    _send_unicode(t)
    time.sleep(0.9)
    pyautogui.press("enter")
    time.sleep(0.8)
    return f"searched the Start menu for {t!r} and pressed enter. verify with list_windows"


# ----------------------------------------------------------------------------
# UI Automation: find and click things by name (accurate, no screenshots needed)
# ----------------------------------------------------------------------------
_INTERESTING = {"Button", "Edit", "MenuItem", "CheckBox", "RadioButton", "ComboBox", "ListItem",
                "TabItem", "Hyperlink", "SplitButton", "TreeItem", "Slider", "Document", "MenuBar", "Menu"}


def _uia_window(hwnd):
    # imported lazily, on the worker thread, so COM is set up on the thread that uses it
    from pywinauto.controls.uiawrapper import UIAWrapper
    from pywinauto.uia_element_info import UIAElementInfo

    return UIAWrapper(UIAElementInfo(handle_or_elem=hwnd))


def _walk(root, seconds: float, limit: int = 3000):
    deadline = time.monotonic() + seconds
    try:
        it = root.iter_descendants()
    except AttributeError:
        it = iter(root.descendants())
    n = 0
    for el in it:
        yield el
        n += 1
        if n >= limit or time.monotonic() > deadline or STOP.is_set():
            return


def _find_element(hwnd, name: str, control_type: str = ""):
    root = _uia_window(hwnd)
    low = name.lower().strip()
    partial = None
    for el in _walk(root, 6.0):
        info = el.element_info
        try:
            ctype = info.control_type
            if control_type and ctype != control_type:
                continue
            nm = (info.name or "").strip()
            aid = (info.automation_id or "").strip()
        except Exception:
            continue
        if nm.lower() == low or (aid and aid.lower() == low):
            return el
        if partial is None and low and low in nm.lower() and (ctype in _INTERESTING or control_type):
            partial = el
    return partial


@tool("List the clickable/typeable things inside a window (buttons, text boxes, menu items, tabs, links...) "
      "by name. Use this to find the exact name to pass to click_element or set_element_text. "
      "Works for most normal Windows apps; browsers and Electron apps expose less.",
      {**_W, "name_filter": ("string", "optional: only elements whose name contains this text"),
       "max_items": ("integer", "how many to return (default 60)")},
      ["window"])
def get_ui_elements(window, name_filter="", max_items=60):
    hwnd = _resolve(window)
    root = _uia_window(hwnd)
    low = str(name_filter or "").lower()
    limit = max(1, min(int(max_items or 60), 150))
    out, seen = [], set()
    for el in _walk(root, 6.0):
        info = el.element_info
        try:
            ctype = info.control_type
            if ctype not in _INTERESTING:
                continue
            nm = (info.name or "").strip()
            aid = (info.automation_id or "").strip()
            if not nm and not aid:
                continue
            if low and low not in nm.lower() and low not in aid.lower():
                continue
            try:
                if not info.visible:
                    continue
            except Exception:
                pass
        except Exception:
            continue
        key = (ctype, nm, aid)
        if key in seen:
            continue
        seen.add(key)
        out.append({"type": ctype, "name": nm[:80], "id": aid[:40]})
        if len(out) >= limit:
            break
    if not out:
        return "found no named elements. this app may not expose them; try look_at_screen + find_on_screen instead"
    return out


@tool("Click a button, menu item, tab, link, checkbox, list item... inside a window, found by its name "
      "(from get_ui_elements). Prefer this over click_at.",
      {**_W, "name": ("string", "the element's name (or id) as shown by get_ui_elements"),
       "control_type": ("string", "optional filter such as Button, MenuItem, TabItem, CheckBox, Hyperlink"),
       "double_click": ("boolean", "double-click instead of a normal click"),
       "use_mouse": ("boolean", "force a real mouse click instead of the accessibility 'invoke' action")},
      ["window", "name"])
def click_element(window, name, control_type="", double_click=False, use_mouse=False):
    hwnd = _resolve(window)
    el = _find_element(hwnd, str(name), str(control_type or ""))
    if el is None:
        return f"error: no element named {name!r} in {_title(hwnd)!r}. use get_ui_elements to see the real names"
    label = f"{el.element_info.control_type} {el.element_info.name!r}"
    if not (double_click or use_mouse):
        try:
            el.invoke()
            return f"clicked {label} (invoke)"
        except Exception:
            pass
    _focus(hwnd)
    if double_click:
        el.double_click_input()
    else:
        el.click_input()
    return f"clicked {label} (mouse)"


@tool("Put text into a text box / search field / combo box found by name. Replaces what's there.",
      {**_W, "name": ("string", "the text box's name (or id) from get_ui_elements"),
       "text": ("string", "the text to put in"),
       "press_enter": ("boolean", "press Enter afterwards")},
      ["window", "name", "text"], confirm=lambda a: _confirm_typing_context())
def set_element_text(window, name, text, press_enter=False):
    hwnd = _resolve(window)
    el = _find_element(hwnd, str(name))
    if el is None:
        return f"error: no element named {name!r} in {_title(hwnd)!r}"
    try:
        el.iface_value.SetValue(str(text))
        how = "value pattern"
    except Exception:
        _focus(hwnd)
        el.click_input()
        time.sleep(0.1)
        pyautogui.hotkey("ctrl", "a")
        _send_unicode(str(text))
        how = "typed"
    if press_enter:
        time.sleep(0.1)
        pyautogui.press("enter")
    return f"set {name!r} ({how})"


@tool("Read the visible text of a window (labels, text boxes, documents) through accessibility. "
      "Good for 'what does it say' questions without a screenshot.",
      {**_W, "max_chars": ("integer", "limit, default 4000")}, ["window"])
def read_window_text(window, max_chars=4000):
    hwnd = _resolve(window)
    root = _uia_window(hwnd)
    limit = max(200, min(int(max_chars or 4000), 12000))
    parts, total, last = [], 0, None
    for el in _walk(root, 6.0):
        info = el.element_info
        try:
            ctype = info.control_type
            if ctype not in ("Text", "Edit", "Document"):
                continue
            txt = (info.name or "").strip()
            if ctype in ("Edit", "Document") and not txt:
                try:
                    txt = (el.iface_value.CurrentValue or "").strip()
                except Exception:
                    txt = ""
        except Exception:
            continue
        if not txt or txt == last:
            continue
        last = txt
        parts.append(txt)
        total += len(txt) + 1
        if total >= limit:
            break
    return "\n".join(parts)[:limit] or "no readable text found. try look_at_screen"


# ----------------------------------------------------------------------------
# keyboard and mouse
# ----------------------------------------------------------------------------
_PW_WORDS = re.compile(
    r"password|passcode|sign in|log in|login|sign-in|2fa|two-factor|verification|one-time|"
    r"credit card|card number|bank|paypal|checkout|payment|wallet|seed phrase",
    re.I,
)


def _confirm_typing_context():
    title = _foreground_title()
    if _PW_WORDS.search(title or ""):
        return f"the active window ('{title[:60]}') looks like a login or payment page"
    return None


user32 = ctypes.WinDLL("user32", use_last_error=True)
_ULONG_PTR = ctypes.c_size_t


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", _ULONG_PTR)]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", _ULONG_PTR)]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int)
user32.SendInput.restype = wintypes.UINT
_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_UNICODE = 0x0004


def _send_unicode(text: str, delay: float = 0.008):
    """Type any text (accents, emoji, other languages) as real keystrokes."""
    for ch in text:
        if STOP.is_set():
            return
        if ch == "\r":
            continue
        if ch == "\n":
            pyautogui.press("enter")
            continue
        if ch == "\t":
            pyautogui.press("tab")
            continue
        data = ch.encode("utf-16-le")
        for i in range(0, len(data), 2):
            code = int.from_bytes(data[i:i + 2], "little")
            for flags in (_KEYEVENTF_UNICODE, _KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP):
                inp = _INPUT(type=1, u=_INPUTUNION(ki=_KEYBDINPUT(0, code, flags, 0, 0)))
                user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))
        time.sleep(delay)


@tool("Type text into whatever has keyboard focus right now (focus the right window or click the field first). "
      "Never use this for passwords or secrets.",
      {"text": ("string", "the text to type (newlines press Enter)"),
       "press_enter": ("boolean", "press Enter afterwards")},
      ["text"], confirm=lambda a: _confirm_typing_context())
def type_text(text, press_enter=False):
    text = str(text)
    if len(text) > 3000:
        return "error: too much text to type at once (3000 characters max)"
    _send_unicode(text)
    if press_enter:
        pyautogui.press("enter")
    return f"typed {len(text)} characters" + (" and pressed enter" if press_enter else "")


def _confirm_keys(args):
    if re.search(r"\bwin(dows)?\b|\bcmd\b", str(args.get("keys", "")).lower()):
        return "this shortcut uses the Windows key (it can open Run, the Start menu, etc.)"
    return None


@tool("Press keys or shortcuts. Separate keys in a combo with +, and separate steps with spaces. "
      "Examples: 'enter', 'ctrl+s', 'alt+tab', 'ctrl+shift+t', 'ctrl+a delete', 'f5', 'esc'.",
      {"keys": ("string", "the keys, e.g. 'ctrl+l' or 'ctrl+a delete'")}, ["keys"], confirm=_confirm_keys)
def press_keys(keys):
    steps = str(keys).lower().split()
    if not steps:
        return "error: no keys given"
    for step in steps:
        parts = [p for p in step.split("+") if p]
        bad = [p for p in parts if p not in pyautogui.KEYBOARD_KEYS]
        if bad:
            return f"error: unknown key(s) {bad}"
    for step in steps:
        if STOP.is_set():
            return "stopped"
        parts = [p for p in step.split("+") if p]
        if len(parts) == 1:
            pyautogui.press(parts[0])
        else:
            pyautogui.hotkey(*parts, interval=0.03)
        time.sleep(0.05)
    return f"pressed {keys}"


@tool("Click at exact screen coordinates (pixels). Use only when click_element can't find the thing; "
      "get coordinates from find_on_screen.",
      {"x": ("integer", "screen x"), "y": ("integer", "screen y"),
       "button": ("string", "mouse button", ["left", "right", "middle"]),
       "clicks": ("integer", "1 = click, 2 = double-click")},
      ["x", "y"])
def click_at(x, y, button="left", clicks=1):
    x, y = int(x), int(y)
    clicks = max(1, min(int(clicks or 1), 3))
    pyautogui.moveTo(x, y, duration=0.15)
    pyautogui.click(x, y, clicks=clicks, interval=0.1, button=button if button in ("left", "right", "middle") else "left")
    return f"clicked ({x}, {y})"


@tool("Click and drag from one screen position to another (move sliders, select text, drag files).",
      {"x1": ("integer", "start x"), "y1": ("integer", "start y"),
       "x2": ("integer", "end x"), "y2": ("integer", "end y")},
      ["x1", "y1", "x2", "y2"])
def drag(x1, y1, x2, y2):
    pyautogui.moveTo(int(x1), int(y1), duration=0.15)
    pyautogui.dragTo(int(x2), int(y2), duration=0.5, button="left")
    return f"dragged ({x1},{y1}) -> ({x2},{y2})"


@tool("Scroll the mouse wheel. Positive scrolls up, negative scrolls down (about 100 per notch is a lot; try 300).",
      {"amount": ("integer", "scroll amount"), "x": ("integer", "optional: move the mouse here first"),
       "y": ("integer", "optional: y for the move")},
      ["amount"])
def scroll(amount, x=None, y=None):
    if x is not None and y is not None:
        pyautogui.moveTo(int(x), int(y), duration=0.1)
    pyautogui.scroll(int(amount))
    return f"scrolled {amount}"


@tool("Wait a few seconds (for a page or app to load). Max 10.", {"seconds": ("number", "seconds to wait")}, ["seconds"])
def wait(seconds):
    end = time.monotonic() + max(0.0, min(float(seconds), 10.0))
    while time.monotonic() < end and not STOP.is_set():
        time.sleep(0.1)
    return "done waiting"


# ----------------------------------------------------------------------------
# eyes: screenshots + vision model
# ----------------------------------------------------------------------------
def _screenshot(max_w: int = 1280):
    with mss.mss() as sct:
        mon = dict(sct.monitors[0])  # all monitors together
        raw = sct.grab(mon)
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
    if img.width > max_w:
        img = img.resize((max_w, max(1, int(img.height * max_w / img.width))), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=75)
    return base64.b64encode(buf.getvalue()).decode(), mon


def _ask_vision(prompt: str, b64: str) -> str:
    if CTX.client is None:
        raise RuntimeError("no Groq API key set")
    model = CTX.settings["vision_model"]
    try:
        resp = CTX.client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b64}},
            ]}],
            temperature=0.2,
            max_tokens=800,
        )
    except Exception as e:
        raise RuntimeError(
            f"the vision model '{model}' failed ({type(e).__name__}: {str(e)[:200]}). "
            "tell the user to pick another with /visionmodel (and /models lists what Groq has)"
        )
    text = resp.choices[0].message.content or ""
    return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()


@tool("Take a screenshot and answer a question about it with a vision model (what app is open, what an error says, "
      "what's on a web page...). Slower than the window/element tools.",
      {"question": ("string", "what you want to know about the screen")}, ["question"])
def look_at_screen(question):
    b64, _ = _screenshot()
    return _ask_vision(
        "This is a screenshot of a Windows desktop (all monitors). Answer concisely and concretely: " + str(question),
        b64,
    )


@tool("Find something on screen by describing it (e.g. 'the blue Send button', 'the search box at the top of the browser') "
      "and get its screen coordinates to use with click_at. Approximate: check the result afterwards.",
      {"description": ("string", "what to find")}, ["description"])
def find_on_screen(description):
    b64, mon = _screenshot()
    answer = _ask_vision(
        f"This is a screenshot of a Windows desktop. Find: {description}\n"
        'Reply with ONLY a JSON object like {"found": true, "x": 512, "y": 300} where x and y are the CENTER of the '
        "target on a 0-1000 grid over the whole image (x=0 is the left edge, x=1000 the right edge, y=0 the top, "
        'y=1000 the bottom). If it is not visible reply {"found": false}.',
        b64,
    )
    m = re.search(r"\{.*?\}", answer, re.S)
    if not m:
        return f"the vision model gave no coordinates: {answer[:200]}"
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return f"couldn't parse the vision answer: {answer[:200]}"
    if not data.get("found"):
        return "not found on screen"
    gx = max(0.0, min(float(data["x"]), 1000.0)) / 1000.0
    gy = max(0.0, min(float(data["y"]), 1000.0)) / 1000.0
    x = int(mon["left"] + gx * mon["width"])
    y = int(mon["top"] + gy * mon["height"])
    return {"found": True, "x": x, "y": y, "note": "approximate. use click_at, then verify the result"}


@tool("Get the screen size(s) and layout of the monitors.")
def screen_info():
    with mss.mss() as sct:
        return [{"left": m["left"], "top": m["top"], "width": m["width"], "height": m["height"]}
                for m in sct.monitors[1:]]


# ----------------------------------------------------------------------------
# clipboard
# ----------------------------------------------------------------------------
@tool("Read the text currently on the clipboard.")
def get_clipboard():
    win32clipboard.OpenClipboard()
    try:
        try:
            return win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)[:4000]
        except TypeError:
            return "(clipboard has no text)"
    finally:
        win32clipboard.CloseClipboard()


@tool("Put text on the clipboard.", {"text": ("string", "text to copy")}, ["text"])
def set_clipboard(text):
    win32clipboard.OpenClipboard()
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, str(text))
    finally:
        win32clipboard.CloseClipboard()
    return "copied"


# ----------------------------------------------------------------------------
# files and shell
# ----------------------------------------------------------------------------
_SENSITIVE_PATH = re.compile(
    r"(\.ssh|\.aws|\.gnupg|id_rsa|id_ed25519|login data|cookies|web data|\.env\b|wallet|"
    r"password|credential|secret|rexadesktop)", re.I)


def _expand(path) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(str(path)))).resolve()


def _confirm_read(args):
    p = str(args.get("path", ""))
    if _SENSITIVE_PATH.search(p):
        return f"read '{p}', which looks like it could hold passwords or private keys"
    return None


@tool("List the files and folders in a directory.", {"path": ("string", "folder path, e.g. ~/Downloads")}, ["path"],
      confirm=_confirm_read)
def list_dir(path):
    p = _expand(path)
    if not p.is_dir():
        return f"error: {p} is not a folder"
    out = []
    for child in sorted(p.iterdir(), key=lambda c: (not c.is_dir(), c.name.lower()))[:200]:
        try:
            out.append({"name": child.name, "type": "folder" if child.is_dir() else "file",
                        "size": child.stat().st_size if child.is_file() else None})
        except OSError:
            continue
    return out


@tool("Read a text file.", {"path": ("string", "file path"), "max_chars": ("integer", "default 8000")}, ["path"],
      confirm=_confirm_read)
def read_file(path, max_chars=8000):
    p = _expand(path)
    if not p.is_file():
        return f"error: {p} is not a file"
    limit = max(200, min(int(max_chars or 8000), 20000))
    with open(p, "r", encoding="utf-8", errors="replace") as f:
        return f.read(limit)


@tool("Create or overwrite a text file (or append to it).",
      {"path": ("string", "file path"), "content": ("string", "text to write"),
       "append": ("boolean", "add to the end instead of overwriting")},
      ["path", "content"], confirm="write to a file on your computer")
def write_file(path, content, append=False):
    p = _expand(path)
    content = str(content)
    if len(content) > 200_000:
        return "error: file too large for this tool"
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a" if append else "w", encoding="utf-8") as f:
        f.write(content)
    return f"{'appended to' if append else 'wrote'} {p} ({len(content)} characters)"


@tool("Run a Windows command line command (cmd) and return its output. Hidden window, 30 second limit.",
      {"command": ("string", "the command to run")}, ["command"],
      confirm="run a command in the Windows shell")
def run_command(command, timeout=30):
    done = subprocess.run(
        str(command), shell=True, capture_output=True, text=True, errors="replace",
        timeout=max(1, min(int(timeout or 30), 60)), cwd=str(Path.home()), creationflags=CREATE_NO_WINDOW,
    )
    out = (done.stdout or "") + (("\n[stderr]\n" + done.stderr) if done.stderr else "")
    return f"exit code {done.returncode}\n{out.strip()}"
