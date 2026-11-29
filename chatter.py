"""Rexa's unprompted remarks: random thoughts, and (only if you turn it on) opinions about your screen.

A remark is one small model call on a background thread; the result comes back to the GUI as `spoke`.
Screen opinions send a downscaled screenshot to your Groq vision model, so they are OFF by default,
skip anything that looks private, and never run while she is busy with a task.
"""
import logging
import random
import re
import threading
import time
from collections import deque

from PySide6.QtCore import QObject, QTimer, Signal

import tools
from personalities import build_chatter_prompt

log = logging.getLogger("rexa.chatter")

FLAVORS = [
    "a random shower thought",
    "a mildly dramatic complaint about living inside a computer",
    "a weird little fun fact",
    "a light roast of the user",
    "a silly question for the user",
    "a fake breaking-news headline about the desktop",
    "a made-up conspiracy theory about the user's computer",
    "a hot take about something trivial",
    "a terrible pun",
    "a comment about what time of day it is",
    "a grudging compliment",
    "a made-up rule she is now enforcing",
    "a reminder to drink water or stretch, in her own style",
    "a pointless prediction about the rest of the day",
]

# windows she won't look at, even with screen opinions on
_PRIVATE = (
    "incognito|inprivate|private browsing|private window|1password|bitwarden|keepass|lastpass|dashlane|"
    "banking|mychart|turbotax|wallet|seed phrase|recovery phrase"
)
_PRIVATE_RE = re.compile(_PRIVATE, re.I)

SCREEN_PROMPT = (
    "This is a screenshot of the user's screen right now. React to what they're doing with your honest opinion or a "
    "funny comment, in one or two short sentences (under 160 characters). Talk about the general activity (a game, "
    "a video, code, shopping, a spreadsheet...), never read out or repeat private text like messages, emails, "
    "names, passwords or account numbers. If the screen shows anything private or sensitive (banking, messages, "
    "logins, medical, adult content), reply with exactly: SKIP\n"
    "Plain text only, no markdown."
)


def _clean(text: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()
    text = text.strip("\"'` \n")
    text = re.sub(r"[*_`#>]", "", text)
    return " ".join(text.split())[:220]


class Chatter(QObject):
    spoke = Signal(str, str)  # text, kind ("random" or "screen")

    def __init__(self, settings, is_busy):
        super().__init__()
        self.s = settings
        self.is_busy = is_busy
        self._recent = deque(maxlen=8)
        self._working = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._fire)
        self.reschedule(first=True)

    # ---------- scheduling ----------
    def active(self) -> bool:
        return bool(self.s["chatter"] or self.s["screen_opinions"])

    def reschedule(self, first: bool = False):
        self._timer.stop()
        if not self.active():
            return
        avg = max(1, int(self.s["chatter_minutes"])) * 60
        delay = random.uniform(40, 100) if first else random.uniform(0.5, 1.5) * avg
        self._timer.start(int(delay * 1000))

    def _fire(self):
        self.reschedule()
        if not self.active() or self.is_busy() or self._working:
            return
        kinds = []
        if self.s["chatter"]:
            kinds.append("random")
        if self.s["screen_opinions"]:
            kinds += ["screen", "screen"]
        self.trigger(random.choice(kinds))

    def trigger(self, kind: str = "random", forced: bool = False):
        """Make her say something now (on a background thread)."""
        if self._working:
            return
        self._working = True
        threading.Thread(target=self._generate, args=(kind, forced), daemon=True, name="rexa-chatter").start()

    # ---------- generating ----------
    def _generate(self, kind: str, forced: bool):
        try:
            client = tools.CTX.client
            if client is None:
                return
            text = None
            if kind == "screen":
                text = self._screen_remark(client)
                if text is None:
                    if forced:
                        self.spoke.emit("i'd have a look, but that window looks private so i'm leaving it alone.", "random")
                    if not self.s["chatter"]:
                        return
            if text is None:
                text = self._random_remark(client)
                kind = "random"
            text = _clean(text)
            if text:
                self._recent.append(text)
                self.spoke.emit(text, kind)
        except Exception:
            log.exception("chatter failed")
        finally:
            self._working = False

    def _chat(self, client, model: str, messages: list, max_tokens: int, temperature: float) -> str:
        kwargs = dict(model=model, messages=messages, temperature=temperature, max_tokens=max_tokens)
        if "gpt-oss" in model:
            kwargs["extra_body"] = {"reasoning_effort": "low"}
        resp = client.chat.completions.create(**kwargs)
        return resp.choices[0].message.content or ""

    def _avoid(self) -> str:
        return (" Don't repeat or closely echo these earlier remarks: " + " | ".join(self._recent)) if self._recent else ""

    def _random_remark(self, client) -> str:
        user = (f"Say ONE short unprompted remark: {random.choice(FLAVORS)}. It is {time.strftime('%A, %I:%M %p')}. "
                f"Under 150 characters.{self._avoid()}")
        return self._chat(client, self.s["model"],
                          [{"role": "system", "content": build_chatter_prompt(self.s)},
                           {"role": "user", "content": user}], 400, 0.95)

    def _screen_remark(self, client):
        title = tools._foreground_title() or ""
        if tools._PW_WORDS.search(title) or _PRIVATE_RE.search(title) or title.lower().startswith("rexa"):
            return None
        b64, _mon = tools._screenshot(1024)
        messages = [
            {"role": "system", "content": build_chatter_prompt(self.s)},
            {"role": "user", "content": [
                {"type": "text", "text": SCREEN_PROMPT + self._avoid()},
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b64}},
            ]},
        ]
        text = _clean(self._chat(client, self.s["vision_model"], messages, 300, 0.8))
        if not text or text.upper().startswith("SKIP"):
            return None
        return text
