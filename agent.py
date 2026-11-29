"""The brain: a tool-calling loop on Groq (OpenAI-compatible API)."""
import json
import logging
import time
from dataclasses import dataclass
from typing import Callable

from openai import (
    APIConnectionError,
    APIError,
    AuthenticationError,
    BadRequestError,
    OpenAI,
    RateLimitError,
)

import tools
import tools_plus  # noqa: F401  (registers the extra tools)
import tools_extra  # noqa: F401  (launch_and_wait, widgets, move_self)
from personalities import build_system_prompt
from settings import GROQ_URL, get_api_key, log_action

log = logging.getLogger("rexa.agent")


@dataclass
class Hooks:
    """How the agent talks to the UI. All of these are called from the worker thread."""
    say: Callable[[str], None]         # final reply to show (and speak)
    event: Callable[[str], None]       # small 'what I'm doing' lines
    status: Callable[[str], None]      # one-word status for the status bar / tray tooltip
    confirm: Callable[[str], bool]     # block until the user approves or denies


class Agent:
    def __init__(self, settings, hooks: Hooks):
        self.s = settings
        self.hooks = hooks
        self.client = None
        self.history: list[dict] = []
        self.reload_client()

    # ---------- setup ----------
    def reload_client(self):
        key = get_api_key()
        self.client = OpenAI(api_key=key, base_url=GROQ_URL, timeout=60, max_retries=1) if key else None
        tools.configure(self.client, self.s)

    def reset(self):
        self.history.clear()

    def _trim(self, keep: int = 40):
        """Forget the oldest messages, but never split a tool call from its result."""
        if len(self.history) <= keep:
            return
        cut = len(self.history) - keep
        while cut < len(self.history) and self.history[cut]["role"] != "user":
            cut += 1
        self.history = self.history[cut:]

    # ---------- one user request ----------
    def run(self, user_text: str):
        tools.STOP.clear()
        if self.client is None:
            self.hooks.say("i don't have a groq api key yet. type /key and paste it.")
            return
        self.history.append({"role": "user", "content": user_text})
        self._trim()
        try:
            self._loop()
        except Exception as e:
            log.exception("agent crashed")
            self.hooks.say(f"that blew up on me: {type(e).__name__}: {str(e)[:200]}")
        finally:
            self.hooks.status("idle")

    def _loop(self):
        schemas = tools.tool_schemas(allow_shell=bool(self.s["allow_shell"]))
        repeats: dict = {}  # (tool, args, result) -> how many times she got the exact same outcome
        for _ in range(int(self.s["max_steps"])):
            if repeats and max(repeats.values()) >= 4:
                self.hooks.say("i'm going in circles (same action, same result, again and again), so i'm stopping. "
                               "tell me what you'd like me to try instead.")
                return
            if tools.STOP.is_set():
                self.hooks.say("stopped.")
                return
            self.hooks.status("thinking...")
            msg = self._complete(schemas)
            if msg is None:
                return  # _complete already told the user what went wrong

            calls = msg.tool_calls or []
            entry = {"role": "assistant", "content": msg.content or ""}
            if calls:
                entry["tool_calls"] = [
                    {"id": c.id, "type": "function",
                     "function": {"name": c.function.name, "arguments": c.function.arguments or "{}"}}
                    for c in calls
                ]
            self.history.append(entry)

            if not calls:
                self.hooks.say((msg.content or "").strip() or "done.")
                return

            if (msg.content or "").strip():
                self.hooks.event(msg.content.strip()[:200])

            for c in calls:
                # every tool call MUST get a result message, even when we skip it
                if tools.STOP.is_set():
                    result = "skipped: the user pressed stop"
                else:
                    result = self._run_tool(c.function.name, c.function.arguments)
                    key = (c.function.name, c.function.arguments or "", result[:300])
                    repeats[key] = repeats.get(key, 0) + 1
                    if repeats[key] >= 3:
                        result += ("\n[loop alert: you have made this exact call and got this exact result several "
                                   "times. stop retrying it. tell the user what is going wrong, or try a different approach.]")
                self.history.append({"role": "tool", "tool_call_id": c.id, "content": result})

        self.hooks.say("i hit my step limit for one request. tell me to keep going if you want me to continue.")

    # ---------- model call with retries ----------
    def _complete(self, schemas):
        model = self.s["model"]
        kwargs = dict(
            model=model,
            messages=[{"role": "system", "content": build_system_prompt(self.s)}, *self.history],
            tools=schemas,
            tool_choice="auto",
            temperature=0.4,
            max_tokens=4096,
        )
        if "gpt-oss" in model:
            kwargs["extra_body"] = {"reasoning_effort": self.s["reasoning_effort"]}

        for attempt in range(3):
            try:
                return self.client.chat.completions.create(**kwargs).choices[0].message
            except AuthenticationError:
                self.hooks.say("groq rejected my api key. type /key to set a new one.")
                return None
            except RateLimitError:
                if attempt < 2:
                    self.hooks.status("rate limited, waiting...")
                    for _ in range(60 if attempt == 0 else 150):  # 6s then 15s, stop-aware
                        if tools.STOP.is_set():
                            return None
                        time.sleep(0.1)
                    continue
                self.hooks.say("groq says i'm out of requests for now (rate limit). try again in a minute.")
                return None
            except BadRequestError as e:
                # gpt-oss sometimes produces a malformed tool call; asking again usually fixes it
                log.warning("bad request: %s", e)
                if attempt < 2:
                    continue
                self.hooks.say(f"the model garbled a tool call twice. try rephrasing. ({str(e)[:150]})")
                return None
            except APIConnectionError:
                self.hooks.say("can't reach groq. are you online?")
                return None
            except APIError as e:
                log.exception("api error")
                self.hooks.say(f"groq error: {str(e)[:200]}")
                return None
        return None

    # ---------- one tool call ----------
    def _run_tool(self, name: str, raw_args: str) -> str:
        try:
            args = json.loads(raw_args or "{}")
        except json.JSONDecodeError:
            return "error: the tool arguments were not valid JSON. call the tool again with a proper JSON object."
        if not isinstance(args, dict):
            args = {}

        shown = ", ".join(f"{k}={str(v)[:40]!r}" for k, v in args.items())
        desc = f"{name}({shown})"

        reason = tools.confirm_reason(name, args)
        if reason:
            self.hooks.status("waiting for your ok...")
            if not self.hooks.confirm(f"Rexa wants to:\n{reason}\n\n{desc[:300]}"):
                log_action(name, args, "DENIED by user")
                return ("denied: the user said no. do not retry this or sneak around it with another tool; "
                        "ask the user what they'd like instead.")

        self.hooks.event(desc[:160])
        self.hooks.status(f"doing: {name}")
        result = tools.execute(name, args)
        log_action(name, args, result)
        return result
