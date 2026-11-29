"""Microphone input: record one spoken request, then turn it into text with Groq's Whisper.

Nothing is recorded in the background. A recording starts only when you click a mic button or press the mic
hotkey, ends by itself when you stop talking (or when you press the button again), and the audio is sent to
Groq only for that one transcription. Nothing is written to disk.
"""
import array
import io
import logging
import math
import queue
import threading
import time
import wave

import tools

log = logging.getLogger("rexa.mic")

RATE = 16000
BLOCK = 1600            # 0.1 s
MAX_SECONDS = 30
WAIT_FOR_SPEECH = 8     # give up if you never start talking
SILENCE_END = 1.3       # seconds of quiet that end the recording


def _rms(block: bytes) -> float:
    samples = array.array("h")
    samples.frombytes(block[: len(block) // 2 * 2])
    if not samples:
        return 0.0
    return math.sqrt(sum(s * s for s in samples) / len(samples))


class Listener:
    def __init__(self, settings):
        self.s = settings
        self.listening = False
        self._stop = threading.Event()
        self._cancel = False

    def start(self, on_text, on_error, on_state):
        """All three callbacks are called from a worker thread (the app turns them into Qt signals)."""
        if self.listening:
            return
        self.listening, self._cancel = True, False
        self._stop.clear()
        threading.Thread(target=self._run, args=(on_text, on_error, on_state), daemon=True, name="rexa-mic").start()

    def finish(self):
        """Stop recording now and transcribe what was heard so far."""
        self._stop.set()

    def cancel(self):
        self._cancel = True
        self._stop.set()

    # ---------- worker ----------
    def _run(self, on_text, on_error, on_state):
        try:
            on_state(True)
            audio = self._record(on_error)
            on_state(False)
            if audio is None or self._cancel:
                return
            on_text(self._transcribe(audio))
        except Exception as e:
            log.exception("mic failed")
            on_state(False)
            on_error(f"the microphone didn't work ({type(e).__name__}: {str(e)[:150]})")
        finally:
            self.listening = False

    def _record(self, on_error):
        try:
            import sounddevice as sd
        except ImportError:
            on_error("microphone support needs one more package: pip install sounddevice")
            return None
        blocks: "queue.Queue[bytes]" = queue.Queue()

        def callback(indata, _frames, _time, _status):
            blocks.put(bytes(indata))

        chunks, noise, floor_n = [], [], 0
        heard_speech, quiet_since, started = False, None, time.monotonic()
        try:
            stream = sd.RawInputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=BLOCK, callback=callback)
        except Exception as e:
            on_error(f"couldn't open the microphone ({str(e)[:140]}). check Windows Settings > Privacy > Microphone.")
            return None
        with stream:
            while not self._stop.is_set():
                try:
                    block = blocks.get(timeout=0.3)
                except queue.Empty:
                    if time.monotonic() - started > 3 and not chunks:
                        on_error("no audio is coming from the microphone. check it isn't muted or blocked in Windows.")
                        return None
                    continue
                chunks.append(block)
                level, now = _rms(block), time.monotonic()
                if floor_n < 4:                      # first 0.4 s = how noisy the room is
                    noise.append(level)
                    floor_n += 1
                    continue
                threshold = max(350.0, 2.5 * (sum(noise) / len(noise)))
                if level > threshold:
                    heard_speech, quiet_since = True, None
                elif heard_speech:
                    quiet_since = quiet_since or now
                    if now - quiet_since >= SILENCE_END:
                        break
                if not heard_speech and now - started > WAIT_FOR_SPEECH:
                    on_error("i didn't hear anything.")
                    return None
                if now - started > MAX_SECONDS:
                    break
        if not heard_speech:
            if not self._cancel:
                on_error("i didn't hear anything.")
            return None
        return b"".join(chunks)

    def _transcribe(self, pcm: bytes) -> str:
        client = tools.CTX.client
        if client is None:
            raise RuntimeError("no Groq API key yet (type /key)")
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(pcm)
        kwargs = dict(file=("speech.wav", buf.getvalue(), "audio/wav"), model=str(self.s["stt_model"]))
        lang = str(self.s["stt_language"] or "").strip()
        if lang:
            kwargs["language"] = lang
        return (client.audio.transcriptions.create(**kwargs).text or "").strip()
