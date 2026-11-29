"""Global hotkeys through the Windows RegisterHotKey API.

Why not the `keyboard` library: it installs a low-level keyboard hook that sees every key you press, can leave
modifier keys feeling "stuck", and does NOT stop Windows or other apps from also reacting to the combo (that is
how ctrl+alt+esc ended up doing two things at once). RegisterHotKey is the official way: Windows hands the combo to
Rexa only, nothing is hooked, and if the combo already belongs to Windows or another app the registration simply
fails and we say so instead of fighting it.
"""
import ctypes
import logging
import threading
from ctypes import wintypes

log = logging.getLogger("rexa.hotkeys")

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012

_MODS = {"alt": MOD_ALT, "ctrl": MOD_CONTROL, "control": MOD_CONTROL, "shift": MOD_SHIFT,
         "win": MOD_WIN, "windows": MOD_WIN}
_KEYS = {"esc": 0x1B, "escape": 0x1B, "space": 0x20, "enter": 0x0D, "return": 0x0D, "tab": 0x09,
         "backspace": 0x08, "insert": 0x2D, "delete": 0x2E, "home": 0x24, "end": 0x23, "pageup": 0x21,
         "pagedown": 0x22, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28}


def parse(combo: str):
    """'ctrl+alt+shift+r' -> (modifier flags, virtual key). Raises ValueError for anything unusable."""
    parts = [p.strip().lower() for p in str(combo or "").split("+") if p.strip()]
    if len(parts) < 2:
        raise ValueError("use at least one modifier plus a key, like ctrl+alt+shift+r")
    mods, vk = 0, None
    for p in parts:
        if p in _MODS:
            mods |= _MODS[p]
        elif vk is not None:
            raise ValueError("only one non-modifier key is allowed")
        elif p in _KEYS:
            vk = _KEYS[p]
        elif len(p) == 1 and p.isalnum():
            vk = ord(p.upper())
        elif p[0] == "f" and p[1:].isdigit() and 1 <= int(p[1:]) <= 24:
            vk = 0x70 + int(p[1:]) - 1
        else:
            raise ValueError(f"don't know the key {p!r}")
    if vk is None:
        raise ValueError("add a key after the modifiers")
    if not mods:
        raise ValueError("needs a modifier (ctrl, alt, shift or win)")
    return mods, vk


def pretty(combo: str) -> str:
    return "+".join(p.strip().capitalize() for p in str(combo).split("+") if p.strip())


class HotkeyManager:
    def __init__(self):
        self._thread = None
        self._tid = 0

    def stop(self):
        if self._thread is not None and self._tid:
            try:
                ctypes.windll.user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
            except Exception:
                log.exception("couldn't stop the hotkey thread")
            self._thread.join(timeout=2)
        self._thread, self._tid = None, 0

    def apply(self, mapping: dict) -> list:
        """mapping: {name: (combo, callback)}. Replaces every hotkey. Returns a list of problems (strings)."""
        self.stop()
        problems, items = [], []
        for name, (combo, cb) in mapping.items():
            if not str(combo or "").strip():
                continue  # blank = this hotkey is off
            try:
                mods, vk = parse(combo)
            except ValueError as e:
                problems.append(f"{name} hotkey {combo!r}: {e}")
                continue
            items.append((name, combo, mods, vk, cb))
        if not items:
            return problems
        ready, fails = threading.Event(), {}
        self._thread = threading.Thread(target=self._run, args=(items, ready, fails), daemon=True, name="rexa-hotkeys")
        self._thread.start()
        ready.wait(3)
        for name, combo, why in fails.values():
            problems.append(f"{name} hotkey {pretty(combo)} couldn't be registered ({why}). "
                            "Windows or another app already uses it; pick a different one in Settings.")
        return problems

    def _run(self, items, ready, fails):
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.windll.kernel32
        user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        self._tid = kernel32.GetCurrentThreadId()
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)  # make sure this thread has a message queue
        callbacks, registered = {}, []
        for i, (name, combo, mods, vk, cb) in enumerate(items, 1):
            if user32.RegisterHotKey(None, i, mods | MOD_NOREPEAT, vk):
                callbacks[i] = cb
                registered.append(i)
            else:
                err = ctypes.get_last_error()
                fails[i] = (name, combo, "already in use" if err == 1409 else f"error {err}")
        ready.set()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY and msg.wParam in callbacks:
                    try:
                        callbacks[msg.wParam]()
                    except Exception:
                        log.exception("hotkey callback failed")
        finally:
            for i in registered:
                user32.UnregisterHotKey(None, i)
