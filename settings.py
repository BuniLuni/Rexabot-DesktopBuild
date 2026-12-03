"""Settings, file locations, logging and API-key storage for Rexa Desktop."""
import json
import logging
import logging.handlers
import os
import sys
import time
from pathlib import Path

APP_NAME = "RexaDesktop"
DATA_DIR = Path(os.environ.get("APPDATA") or Path.home()) / APP_NAME
DATA_DIR.mkdir(parents=True, exist_ok=True)

SETTINGS_FILE = DATA_DIR / "settings.json"
LOG_FILE = DATA_DIR / "rexa.log"
ACTION_LOG = DATA_DIR / "actions.log"

GROQ_URL = "https://api.groq.com/openai/v1"


def resource_path(rel: str) -> Path:
    """A file shipped with the app: next to the .pyw when running from source, inside the bundle when packaged."""
    base = Path(getattr(sys, "_MEIPASS", "") or Path(__file__).resolve().parent)
    return base / rel


DEFAULT_AVATAR = resource_path("assets/default_avatar.png")   # her default picture (you drop the file in assets/)

DEFAULTS = {
    "model": "openai/gpt-oss-120b",        # the agent brain (tool calling)
    "vision_model": "qwen/qwen3.8-27b",    # only used when she has to look at a screenshot
    "reasoning_effort": "low",             # low / medium / high (gpt-oss only). low = much faster tool loops
    "tts": False,                          # speak replies out loud
    "voice": "en-US-AriaNeural",           # same voice family rexabot uses
    "personality": "sassy",                # a built-in name, or "custom:<name>" for one you wrote
    "custom_personalities": {},            # {name: description}, edited in Settings > Personalities
    "extra_instructions": "",
    # Global hotkeys use RegisterHotKey, so a combo Windows already owns is refused instead of shared.
    # ctrl+alt+shift+<letter> is free in stock Windows. Leave one blank to switch just that hotkey off.
    "hotkeys_enabled": True,
    "hotkey": "ctrl+alt+shift+r",          # open the quick chat bubble
    "kill_hotkey": "ctrl+alt+shift+x",     # stop whatever she is doing, right now
    "mic_hotkey": "ctrl+alt+shift+m",      # start / stop listening (only when the microphone is enabled)
    "max_steps": 25,                       # tool calls she may chain for one request
    "hide_while_working": True,            # hide the chat window so it can't block clicks
    "allow_shell": True,                   # lets her use run_command (always asks first)

    # ---- microphone (off by default; audio is only recorded when you press the mic button / hotkey) ----
    "mic_enabled": False,                  # show mic buttons + allow the mic hotkey
    "mic_auto_send": True,                 # send what she heard straight away (off = it just fills the box)
    "stt_model": "whisper-large-v3-turbo", # Groq speech-to-text model
    "stt_language": "en",                  # "" = auto-detect

    # ---- her on-desktop avatar ----
    "avatar_enabled": True,                # show the floating picture
    "avatar_image": "",                    # path to her private copy of the picture ("" = purple R)
    "avatar_shape": "circle",              # circle, rounded, squircle, square, diamond, hexagon, star, heart
    "avatar_size": 120,                    # pixels (60-400)
    "avatar_opacity": 100,                 # percent (30-100)
    "avatar_border": True,
    "avatar_border_color": "#ffffff",
    "avatar_on_top": True,                 # stay above other windows
    "avatar_click_through_when_working": True,  # clicks pass through her while she works
    "avatar_pos": None,                    # [x, y] of her top-left corner; None = bottom-right
    "avatar_wander": False,                # she strolls to a new spot on her own every so often
    "avatar_click_opens_chat": False,      # False: clicking her opens the quick bubble. True: the full chat window

    # ---- random chatter ----
    "chatter": True,                       # say random stuff once in a while (speech bubble)
    "chatter_minutes": 6.0,                # average minutes between remarks (0.25 - 180)
    "screen_opinions": False,              # let her look at your screen and comment (sends screenshots to Groq)

    # ---- desktop widgets ----
    "widgets": [],                         # saved widgets, managed by Rexa (don't hand-edit)
    "widgets_on_top": True,
    "widgets_click_through_when_working": True,

    # ---- window powers (each one is off until you switch it on) ----
    "fx_follow_active": False,             # hop over to whichever window you're using
    "fx_perch": False,                     # now and then sit on top of a window (and ride it when it moves)
    "fx_drag": False,                      # now and then grab a window by its title bar and carry it somewhere
    "fx_seconds": 60,                      # average seconds between perch / drag moves (10-900)

    # ---- RexaBot network (one switch = send AND receive) ----
    "net_enabled": False,
    "net_username": "",                    # the name other people see: "<name>'s rexabot"
    "net_auto_reply": True,                # answer direct messages from other rexabots on her own
    "net_blocked": [],                     # usernames whose messages are ignored
    "net_url": "",                         # Supabase project URL ("" = the one in config.py)
    "net_key": "",                         # Supabase anon key   ("" = the one in config.py)
    "net_random": False,                   # connect with a random rexabot now and then (and let them find me)
    "net_random_minutes": 15.0,            # about how often she looks for a random match while she's alone
    "net_requests": "ask",                 # when someone asks to connect: "ask" | "auto" | "off"
    "net_share_avatar": True,              # let the bots she talks to see her picture (a small copy is uploaded)
    "net_user_chat_auto": False,           # switch direct human chat on by myself as soon as we connect
    "net_chat_turns": 6,                   # how many replies in a row the two bots swap on their own
    "net_session_minutes": 10,             # random connections end after this long (0 = never)

    # ---- updates (from her GitHub releases) ----
    "auto_update": True,                   # look for a new version now and then
    "auto_update_install": True,           # install it by itself (off = just tell you)
    "update_check_hours": 6,
    "update_repo": "",                     # "owner/repo" ("" = the one in config.py)

    "settings_version": 4,
}


class Settings:
    def __init__(self):
        self._data = dict(DEFAULTS)
        self.load()

    def load(self):
        try:
            with open(SETTINGS_FILE, encoding="utf-8") as f:
                saved = json.load(f)
            for key, value in saved.items():
                if key in DEFAULTS:
                    self._data[key] = value
            version = int(saved.get("settings_version", 1))
            if version < 2:
                # v2: reasoning effort "low" makes every tool step noticeably faster
                self._data["reasoning_effort"] = "low"
            if version < 3:
                # v3: the old defaults fought with Windows shortcuts; move people who never changed them
                if self._data["hotkey"] == "ctrl+alt+r":
                    self._data["hotkey"] = DEFAULTS["hotkey"]
                if self._data["kill_hotkey"] == "ctrl+alt+esc":
                    self._data["kill_hotkey"] = DEFAULTS["kill_hotkey"]
            if version < 4:
                self._data["settings_version"] = 4
                self.save()
        except FileNotFoundError:
            pass
        except Exception:
            logging.getLogger("rexa.settings").exception("couldn't load settings")

    def save(self):
        try:
            tmp = SETTINGS_FILE.with_suffix(".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._data, f, indent=2)
            os.replace(tmp, SETTINGS_FILE)
        except Exception:
            logging.getLogger("rexa.settings").exception("couldn't save settings")

    def __getitem__(self, key):
        return self._data[key]

    def __setitem__(self, key, value):
        self._data[key] = value
        self.save()


# ---------- API key (env var first, then Windows Credential Manager) ----------
def get_api_key() -> str:
    key = os.environ.get("GROQ_API_KEY", "").strip()
    if key:
        return key
    try:
        import keyring
        return (keyring.get_password(APP_NAME, "groq_api_key") or "").strip()
    except Exception:
        return ""


def save_api_key(key: str) -> bool:
    try:
        import keyring
        keyring.set_password(APP_NAME, "groq_api_key", key.strip())
        return True
    except Exception:
        logging.getLogger("rexa.settings").exception("couldn't store the api key")
        return False


# ---------- logging ----------
def setup_logging():
    handler = logging.handlers.RotatingFileHandler(
        LOG_FILE, maxBytes=500_000, backupCount=2, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)

    # pythonw has no console, so anything that prints would crash without these
    if sys.stdout is None or sys.stderr is None:
        stream = open(DATA_DIR / "stderr.log", "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = stream
        if sys.stderr is None:
            sys.stderr = stream

    def hook(exc_type, exc, tb):
        logging.getLogger("rexa").critical("uncaught exception", exc_info=(exc_type, exc, tb))

    sys.excepthook = hook


def log_action(name: str, args: dict, result: str):
    """One line per tool call, so you can always see what she did."""
    try:
        if ACTION_LOG.exists() and ACTION_LOG.stat().st_size > 1_000_000:
            os.replace(ACTION_LOG, ACTION_LOG.with_suffix(".old"))
        shown = args
        if name == "type_text":  # don't write typed text to disk
            shown = {"chars": len(str(args.get("text", "")))}
        with open(ACTION_LOG, "a", encoding="utf-8") as f:
            f.write(
                f"{time.strftime('%Y-%m-%d %H:%M:%S')} {name} "
                f"{json.dumps(shown, ensure_ascii=False, default=str)[:300]} -> {str(result)[:200]!r}\n"
            )
    except Exception:
        pass
