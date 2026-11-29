"""Rexa's voice (text to speech) with Microsoft's neural voices through edge-tts, played with Windows' built-in player.

If you already have your own speech.py with a Speaker class (speak(text, force=False), stop(), on_error),
keep yours: nothing else in Rexa needs this one.
"""
import asyncio
import ctypes
import logging
import os
import queue
import re
import threading
import time
import uuid

from settings import DATA_DIR

log = logging.getLogger("rexa.speech")


class Speaker:
    def __init__(self, settings):
        self.s = settings
        self.on_error = None          # set by the app: called with a short message when speech fails
        self._q: "queue.Queue[str]" = queue.Queue()
        self._stop = threading.Event()
        self._warned = False
        threading.Thread(target=self._worker, daemon=True, name="rexa-tts").start()

    def speak(self, text: str, force: bool = False):
        if not (force or self.s["tts"]):
            return
        text = re.sub(r"https?://\S+", "a link", str(text or ""))
        text = re.sub(r"[*_`#>]", "", text).strip()
        if text:
            self._q.put(text[:600])

    def stop(self):
        while True:
            try:
                self._q.get_nowait()
            except queue.Empty:
                break
        self._stop.set()

    def _worker(self):
        while True:
            text = self._q.get()
            self._stop.clear()
            try:
                self._say(text)
            except Exception as e:
                log.exception("tts failed")
                if not self._warned and self.on_error:
                    self._warned = True
                    self.on_error(f"voice replies failed ({type(e).__name__}: {str(e)[:120]}). "
                                  "check your internet connection and that edge-tts is installed.")

    @staticmethod
    def _synthesize(text: str, voice: str, path: str):
        """Make the mp3 with edge-tts, in this process.

        In the packaged app asyncio's default thread pool failed with "'lazy_import' object is not callable"
        (concurrent.futures.ThreadPoolExecutor was a lazy placeholder). So give the loop a real executor,
        imported straight from concurrent.futures.thread, before edge-tts needs one for its DNS lookup.
        """
        import edge_tts
        from concurrent.futures.thread import ThreadPoolExecutor

        async def run():
            asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=4))
            await edge_tts.Communicate(text, voice).save(path)

        asyncio.run(run())

    def _say(self, text: str):
        folder = DATA_DIR / "tts"
        folder.mkdir(exist_ok=True)
        path = folder / f"{uuid.uuid4().hex}.mp3"
        try:
            self._synthesize(text, str(self.s["voice"]), str(path))
            if self._stop.is_set():
                return
            self._play(str(path))
        finally:
            try:
                os.remove(path)
            except OSError:
                pass

    @staticmethod
    def _mci(command: str) -> str:
        buf = ctypes.create_unicode_buffer(256)
        ctypes.windll.winmm.mciSendStringW(command, buf, 255, 0)
        return buf.value

    def _play(self, path: str):
        """Play an mp3 with Windows' built-in MCI player (no extra packages needed)."""
        alias = "rexa_tts"
        self._mci(f"close {alias}")
        self._mci(f'open "{path}" type mpegvideo alias {alias}')
        try:
            self._mci(f"play {alias}")
            time.sleep(0.15)
            while not self._stop.is_set() and self._mci(f"status {alias} mode") == "playing":
                time.sleep(0.05)
            self._mci(f"stop {alias}")
        finally:
            self._mci(f"close {alias}")
