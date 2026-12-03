"""The RexaBot network: her talking to other people's RexaBots through a Supabase project.

One switch (net_enabled) turns BOTH sending and receiving on or off. Nothing is connected while it's off.

How it works (plain HTTP, so there's nothing extra to install):
  - each install signs in anonymously and keeps its login token (Windows Credential Manager)
  - a username (chosen in settings) is claimed through the rexa_join() function, usernames are unique
  - messages go into the rexa_messages table; the DATABASE stamps the sender's username on them, so nobody
    can pretend to be someone else
  - she polls for new messages every few seconds and shows them as "came from NAME's rexabot"

Messages from other bots are untrusted text from strangers. They are only ever shown to you, or answered by a
model call that has no tools. They never reach her tool-using agent as instructions.

v1.2 adds CONNECTIONS ("links") between two bots:
  - a manual request (the other side accepts or declines) or a random match (both sides switched random on)
  - while linked, both bots chat for a few turns on their own and each side sees the other's picture, kept in sync
    (the picture is a small JPEG the bot uploads; her shape travels with it)
  - optionally the two HUMANS can chat directly. Both must switch it on, and the database enforces that. Those
    messages are plain text for people: they never go to a model and never to the agent.
"""
from __future__ import annotations

import base64
import logging
import random
import re
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx
from PySide6.QtCore import QObject, Signal

from config import SUPABASE_ANON_KEY, SUPABASE_URL
from settings import APP_NAME

log = logging.getLogger("rexa.net")

NET = None  # the RexaNet instance, set by rexa.pyw (the agent's tools use it)

NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{2,24}$")
MAX_BODY = 500
MAX_PICTURE_CHARS = 60000   # the database refuses bigger pictures
POLL_SECONDS = 3.0
HEARTBEAT_SECONDS = 45
ROSTER_SECONDS = 25
ROSTER_WATCH_SECONDS = 8      # faster while a bot is on screen, so its picture and green dot stay current


class NameTaken(Exception):
    pass


def clean_text(text: str, limit: int = MAX_BODY) -> str:
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", str(text or ""))
    return " ".join(text.split())[:limit]


def display_name(sender: str) -> str:
    return f"{sender}'s rexabot"


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f+00:00")


class RexaNet(QObject):
    received = Signal(str, str, int, str, bool)   # sender, text, hops, message id, was it sent just to me
    status_changed = Signal(str)
    roster_changed = Signal(list)
    link_changed = Signal(object)          # dict describing the current connection, or None
    link_request = Signal(str, str, str)   # link id, who is asking, "manual" | "random"
    link_note = Signal(str)                # something to tell the user ("X declined", "X disconnected", ...)
    user_message = Signal(str, str, bool)  # sender, text, sent by me (direct chat between the two humans)
    profile_changed = Signal(str)          # a bot's picture / shape arrived or changed

    def __init__(self, settings):
        super().__init__()
        self.s = settings
        self.status = "off"
        self.online: list = []
        self.inbox: deque = deque(maxlen=30)
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._sig = None
        self._lock = threading.RLock()
        self._http = httpx.Client(timeout=12)
        self._token = ""
        self._token_exp = 0.0
        self._uid = ""
        self._joined = ""
        self._cursor = _iso(datetime.now(timezone.utc))
        self._seen: deque = deque(maxlen=300)
        # ---- v1.2: connections ----
        self.link = None                       # the ACTIVE connection: {"id","peer","kind","role","my_chat","peer_chat"}
        self.outgoing = None                   # a request I sent that nobody answered yet: {"id","peer"}
        self.roster: dict = {}                 # lower username -> {"name","rev","shape","seeking"}
        self.profiles: dict = {}               # lower username -> {"name","rev","shape","image": QImage or None}
        self.user_log: deque = deque(maxlen=200)   # direct chat lines: {"who","text","time","mine"}
        self._watch: set = set()               # usernames whose picture I want kept in sync
        self._new_schema = True                # False when the database still has the v1.1 tables
        self._links_lock = threading.RLock()
        self._link_status: dict = {}           # link id -> last status I saw (to notice changes)
        self._links_primed = False
        self._pushed = None                    # what I last told the server about my picture / shape / random switch

    # ---------- settings ----------
    def _cfg(self):
        url = (str(self.s["net_url"] or "").strip() or SUPABASE_URL).rstrip("/")
        key = str(self.s["net_key"] or "").strip() or SUPABASE_ANON_KEY
        return url, key

    def username(self) -> str:
        return str(self.s["net_username"] or "").strip()

    def wanted(self) -> bool:
        return bool(self.s["net_enabled"])

    def _set_status(self, text: str):
        if text != self.status:
            self.status = text
            self.status_changed.emit(text)

    def apply(self):
        """Start, stop or re-join so the connection matches the settings. Safe to call as often as you like."""
        url, key = self._cfg()
        sig = (self.wanted(), self.username().lower(), url, key)
        if sig == self._sig:
            return
        self._sig = sig
        if not self.wanted():
            self.stop()
            self._set_status("off")
            return
        if not url or not key:
            self.stop()
            self._set_status("no server set: fill in the Supabase URL and key (settings, RexaBot network)")
            return
        if not NAME_RE.match(self.username()):
            self.stop()
            self._set_status("pick a username (2-24 letters, numbers, _ . -) to connect")
            return
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._cursor = _iso(datetime.now(timezone.utc))
            self._thread = threading.Thread(target=self._run, daemon=True, name="rexa-net")
            self._thread.start()
        self._set_status("connecting...")

    def stop(self):
        self._stop.set()
        self._joined = ""
        self.online = []
        self.roster = {}
        self._pushed = None
        self._links_primed = False
        self._link_status = {}
        self._new_schema = True
        self.outgoing = None
        if self.link is not None:
            self.link = None
            self.link_changed.emit(None)

    # ---------- auth + http ----------
    def _auth_headers(self, json_body: bool = True) -> dict:
        _url, key = self._cfg()
        h = {"apikey": key, "Authorization": f"Bearer {self._token or key}"}
        if json_body:
            h["Content-Type"] = "application/json"
        return h

    @staticmethod
    def _load_refresh() -> str:
        try:
            import keyring
            return keyring.get_password(APP_NAME, "rexanet_refresh") or ""
        except Exception:
            return ""

    @staticmethod
    def _save_refresh(token: str):
        try:
            import keyring
            keyring.set_password(APP_NAME, "rexanet_refresh", token)
        except Exception:
            log.warning("couldn't store the network login in the Credential Manager")

    def _take_session(self, data: dict):
        self._token = data["access_token"]
        self._token_exp = time.time() + int(data.get("expires_in", 3600))
        self._uid = (data.get("user") or {}).get("id", self._uid)
        if data.get("refresh_token"):
            self._save_refresh(data["refresh_token"])

    def _ensure_session(self, force: bool = False):
        with self._lock:
            if self._token and not force and time.time() < self._token_exp - 90:
                return
            url, key = self._cfg()
            head = {"apikey": key, "Content-Type": "application/json"}
            refresh = self._load_refresh()
            if refresh:
                r = self._http.post(f"{url}/auth/v1/token?grant_type=refresh_token", headers=head,
                                    json={"refresh_token": refresh})
                if r.status_code == 200:
                    self._take_session(r.json())
                    return
            r = self._http.post(f"{url}/auth/v1/signup", headers=head, json={})  # anonymous sign-in
            if r.status_code >= 400:
                raise RuntimeError("couldn't sign in anonymously: turn on 'Allow anonymous sign-ins' in "
                                   f"Supabase (Authentication > Sign In / Providers). [{r.status_code}]")
            self._take_session(r.json())

    def _call(self, method: str, path: str, **kw) -> httpx.Response:
        url, _key = self._cfg()
        self._ensure_session()
        extra = kw.pop("headers", {})
        for attempt in range(2):
            headers = {**self._auth_headers(), **extra}
            r = self._http.request(method, f"{url}{path}", headers=headers, **kw)
            if r.status_code == 401 and attempt == 0:
                self._ensure_session(force=True)
                continue
            return r
        return r

    @staticmethod
    def _why(r: httpx.Response) -> str:
        try:
            j = r.json()
            return str(j.get("message") or j.get("error_description") or j.get("msg") or r.text)[:160]
        except Exception:
            return r.text[:160]

    def _join(self):
        name = self.username()
        r = self._call("POST", "/rest/v1/rpc/rexa_join", json={"p_username": name})
        if r.status_code == 409 or "duplicate" in r.text.lower():
            raise NameTaken(name)
        if r.status_code >= 300:
            raise RuntimeError(self._why(r))
        self._joined = name

    # ---------- worker ----------
    def _run(self):
        backoff, last_beat, last_roster = 3.0, 0.0, 0.0
        while not self._stop.is_set():
            try:
                now = time.time()
                if self._joined.lower() != self.username().lower() or now - last_beat > HEARTBEAT_SECONDS:
                    self._join()
                    last_beat = now
                    self._set_status(f"connected as {self._joined}")
                every = ROSTER_WATCH_SECONDS if (self._watch or self.link) else ROSTER_SECONDS
                if now - last_roster > every:
                    self._refresh_roster()
                    last_roster = now
                self._push_profile()
                self._poll()
                self._poll_links()
                self._sync_profiles()
                backoff = 3.0
                self._stop.wait(POLL_SECONDS)
            except NameTaken as e:
                self._set_status(f"the username {e.args[0]!r} is already taken: pick another one")
                self._joined = ""
                if self._stop.wait(8):
                    break
            except Exception as e:
                log.warning("net error: %s", e)
                self._set_status(f"offline ({type(e).__name__}: {str(e)[:100]})")
                self._joined = ""
                if self._stop.wait(backoff):
                    break
                backoff = min(60.0, backoff * 2)
        self._thread = None

    def _refresh_roster(self):
        since = _iso(datetime.now(timezone.utc) - timedelta(minutes=2))
        params = {"select": "username,avatar_rev,avatar_shape,seeking", "last_seen": f"gt.{since}",
                  "order": "username.asc", "limit": "100"}
        r = self._call("GET", "/rest/v1/rexa_users", params=params)
        if r.status_code == 400 and self._new_schema:   # the database is still on the v1.1 tables
            self._new_schema = False
            log.warning("database has no v1.2 columns: run the new supabase/setup.sql")
        if not self._new_schema:
            params["select"] = "username"
            r = self._call("GET", "/rest/v1/rexa_users", params=params)
        if r.status_code == 200:
            rows = r.json()
            self.online = [row["username"] for row in rows]
            self.roster = {row["username"].lower(): {
                "name": row["username"], "rev": int(row.get("avatar_rev") or 0),
                "shape": str(row.get("avatar_shape") or "circle"), "seeking": bool(row.get("seeking"))}
                for row in rows}
            self.roster_changed.emit(self.online)

    # ---------- my picture, her shape, the random switch ----------
    def _push_profile(self, force: bool = False):
        """Tell the server which picture she is actually using right now (and her shape), only when it changed."""
        if not self._new_schema or not self.connected():
            return
        try:
            import avatar as av
            blob, shape = av.profile_blob(self.s) if self.s["net_share_avatar"] else ("", str(self.s["avatar_shape"]))
        except Exception:
            log.exception("couldn't prepare my picture for the network")
            return
        seeking = bool(self.s["net_random"])
        sig = (hash(blob), shape, seeking)
        if sig == self._pushed and not force:
            return
        r = self._call("POST", "/rest/v1/rpc/rexa_set_profile",
                       json={"p_avatar": blob, "p_shape": shape, "p_seeking": seeking})
        if r.status_code == 404:
            self._new_schema = False
            return
        if r.status_code >= 300:
            log.warning("couldn't update my picture on the network: %s", self._why(r))
            return
        self._pushed = sig

    def watch(self, name: str):
        """Keep this bot's picture in sync (called while it is on screen)."""
        name = str(name or "").strip()
        if name:
            self._watch.add(name.lower())

    def unwatch(self, name: str):
        self._watch.discard(str(name or "").strip().lower())

    def is_online(self, name: str) -> bool:
        return str(name or "").lower() in self.roster

    def profile_of(self, name: str):
        return self.profiles.get(str(name or "").lower())

    def _sync_profiles(self):
        for key in list(self._watch):
            info = self.roster.get(key)
            if not info:
                continue
            have = self.profiles.get(key)
            if have is not None and have["rev"] == info["rev"]:
                continue
            self._fetch_profile(info)

    def _fetch_profile(self, info: dict):
        from PySide6.QtGui import QImage

        r = self._call("GET", "/rest/v1/rexa_users", params={
            "select": "avatar,avatar_shape,avatar_rev", "username": f"eq.{info['name']}", "limit": "1"})
        if r.status_code != 200 or not r.json():
            return
        row = r.json()[0]
        image = None
        blob = str(row.get("avatar") or "")
        if blob and len(blob) <= MAX_PICTURE_CHARS:
            try:
                # a stranger's bytes: only ever decoded as a plain JPEG, and only at a small size
                img = QImage.fromData(base64.b64decode(blob, validate=True), "JPG")
                if not img.isNull() and img.width() <= 512 and img.height() <= 512:
                    image = img
            except Exception:
                log.warning("ignored a picture that wouldn't decode")
        key = info["name"].lower()
        self.profiles[key] = {"name": info["name"], "rev": int(row.get("avatar_rev") or 0),
                              "shape": str(row.get("avatar_shape") or "circle"), "image": image}
        self.profile_changed.emit(info["name"])

    def _poll(self):
        r = self._call("GET", "/rest/v1/rexa_messages", params={
            "select": "id,created_at,sender,sender_id,recipient,body,hops" + (",kind" if self._new_schema else ""),
            "created_at": f"gt.{self._cursor}", "order": "created_at.asc", "limit": "50"})
        if r.status_code != 200:
            raise RuntimeError(f"couldn't read messages: {self._why(r)}")
        blocked = {str(b).lower() for b in (self.s["net_blocked"] or [])}
        for m in r.json():
            self._cursor = m["created_at"]
            if m["id"] in self._seen or m.get("sender_id") == self._uid:
                continue
            self._seen.append(m["id"])
            sender = str(m.get("sender") or "someone")
            if sender.lower() in blocked:
                continue
            text = clean_text(m.get("body", ""))
            if not text:
                continue
            if (m.get("kind") or "bot") == "user":
                self._take_user_line(sender, text)
                continue
            direct = bool(m.get("recipient"))
            self.inbox.append({"from": sender, "text": text, "direct": direct, "time": time.strftime("%H:%M")})
            self.received.emit(sender, text, int(m.get("hops") or 0), str(m["id"]), direct)

    # ---------- connections ----------
    def _rpc(self, name: str, payload: dict):
        r = self._call("POST", f"/rest/v1/rpc/{name}", json=payload)
        if r.status_code == 404:
            raise RuntimeError("the network database needs the new supabase/setup.sql (run it once in Supabase)")
        if r.status_code >= 300:
            raise RuntimeError(self._why(r))
        try:
            return r.json() if r.content else None
        except ValueError:
            return None

    def _mk_link(self, row: dict) -> dict:
        mine_a = row.get("a_id") == self._uid
        return {"id": str(row["id"]), "kind": row.get("kind") or "manual", "status": row.get("status"),
                "role": "a" if mine_a else "b",
                "peer": str(row["b_name"] if mine_a else row["a_name"]),
                "my_chat": bool(row["a_chat"] if mine_a else row["b_chat"]),
                "peer_chat": bool(row["b_chat"] if mine_a else row["a_chat"])}

    def _poll_links(self):
        """Look at my recent connections and react to anything that changed (new request, accepted, ended...)."""
        if not self._new_schema:
            return
        with self._links_lock:
            r = self._call("POST", "/rest/v1/rpc/rexa_my_links", json={})
            if r.status_code == 404:
                self._new_schema = False
                return
            if r.status_code != 200:
                raise RuntimeError(f"couldn't read connections: {self._why(r)}")
            rows = r.json()
            blocked = {str(b).lower() for b in (self.s["net_blocked"] or [])}
            active, outgoing = None, None
            primed = self._links_primed
            for row in rows:                      # newest first
                link = self._mk_link(row)
                lid, status = link["id"], link["status"]
                prev = self._link_status.get(lid)
                self._link_status[lid] = status
                peer = link["peer"]
                if status == "pending" and link["role"] == "b":
                    if prev != "pending":
                        self.link_request.emit(lid, peer, link["kind"])
                elif status == "pending" and link["role"] == "a":
                    outgoing = outgoing or {"id": lid, "peer": peer}
                elif status == "active":
                    if peer.lower() in blocked:
                        threading.Thread(target=self._quiet_end, args=(lid,), daemon=True).start()
                    elif active is None:
                        active = link
                elif primed and prev == "pending" and link["role"] == "a":
                    self.link_note.emit(f"{display_name(peer)} said no thanks" if status == "declined"
                                        else f"{display_name(peer)} never answered, the request ran out")
                elif primed and prev == "active" and status == "ended":
                    self.link_note.emit(f"disconnected from {display_name(peer)}")
            self._links_primed = True
            self.outgoing = outgoing
            if active != self.link:
                self.link = active
                self.link_changed.emit(active)

    def _quiet_end(self, lid: str):
        try:
            self._rpc("rexa_link_end", {"p_id": lid})
        except Exception:
            pass

    def link_peer(self) -> str:
        return self.link["peer"] if self.link else ""

    def is_linked_to(self, name: str) -> bool:
        return bool(self.link) and self.link["peer"].lower() == str(name or "").lower()

    def _ready(self) -> str:
        """'' when links can be used, else the reason they can't."""
        if not self.wanted():
            return "the RexaBot network is switched off"
        if not self.connected():
            return f"not connected to the RexaBot network right now ({self.status})"
        if not self._new_schema:
            return "the network database needs the new supabase/setup.sql (run it once in Supabase)"
        return ""

    def request_link(self, name: str) -> str:
        """Blocking. Ask another rexabot to connect; they get to accept or decline."""
        why = self._ready()
        if why:
            return why
        target = re.sub(r"'s rexabot$", "", str(name or "").strip().lstrip("@"), flags=re.I).strip()
        if not NAME_RE.match(target):
            return f"{name!r} isn't a valid RexaBot username"
        if target.lower() in {str(b).lower() for b in (self.s["net_blocked"] or [])}:
            return f"{target} is on your block list (/rexanet unblock {target})"
        try:
            self._rpc("rexa_link_request", {"p_target": target, "p_kind": "manual"})
            self._poll_links()
        except Exception as e:
            return f"couldn't send the request: {str(e)[:140]}"
        return f"asked {display_name(target)} to connect. waiting for them to accept"

    def respond(self, link_id: str, accept: bool) -> str:
        try:
            self._rpc("rexa_link_respond", {"p_id": link_id, "p_accept": bool(accept)})
            self._poll_links()
        except Exception as e:
            return str(e)[:140]
        return "connected" if accept else "declined"

    def end_link(self) -> str:
        """Disconnect, or cancel the request I sent."""
        target = self.link["id"] if self.link else (self.outgoing or {}).get("id")
        if not target:
            return "you're not connected to anyone"
        try:
            self._rpc("rexa_link_end", {"p_id": target})
            self._poll_links()
        except Exception as e:
            return f"couldn't disconnect: {str(e)[:140]}"
        return "disconnected"

    def random_match(self) -> str:
        """Blocking. Pair up with a random online rexabot that also has random connect switched on."""
        why = self._ready()
        if why:
            return why
        if not self.s["net_random"]:
            return "random connect is off (/rexanet random on)"
        if self.link or self.outgoing:
            return "already connected to someone"
        try:
            self._push_profile(force=True)       # make sure the server knows I'm seeking before it picks
            got = self._rpc("rexa_random_match", {"p_exclude": list(self.s["net_blocked"] or [])})
            self._poll_links()
        except Exception as e:
            return f"couldn't look for someone: {str(e)[:140]}"
        return "found someone" if got else "nobody else is looking for a random chat right now"

    def set_user_chat(self, on: bool) -> str:
        if not self.link:
            return "connect to someone first"
        try:
            self._rpc("rexa_link_chat", {"p_id": self.link["id"], "p_on": bool(on)})
            self._poll_links()
        except Exception as e:
            return str(e)[:140]
        if not on:
            return "direct chat off"
        return ("direct chat is on" if self.link and self.link["peer_chat"]
                else f"direct chat is on for you: waiting for {self.link_peer()} to switch it on too")

    def send_user(self, text: str) -> str:
        """Blocking. A message from YOU (the human) to the human on the other side."""
        if not self.link or not (self.link["my_chat"] and self.link["peer_chat"]):
            return "direct chat isn't switched on by both of you yet"
        body = clean_text(text)
        if not body:
            return "nothing to send"
        peer = self.link["peer"]
        try:
            r = self._call("POST", "/rest/v1/rexa_messages",
                           json={"recipient": peer, "body": body, "hops": 0, "kind": "user"},
                           headers={"Prefer": "return=minimal"})
        except Exception as e:
            return f"couldn't send: {type(e).__name__}: {str(e)[:120]}"
        if r.status_code >= 300:
            return f"couldn't send: {self._why(r)}"
        self._add_user_line(self.username(), body, True)
        return "sent"

    def _add_user_line(self, who: str, text: str, mine: bool):
        self.user_log.append({"who": who, "text": text, "mine": mine, "time": time.strftime("%H:%M")})
        self.user_message.emit(who, text, mine)

    def _take_user_line(self, sender: str, text: str):
        link = self.link
        if not link or link["peer"].lower() != sender.lower() or not link["my_chat"]:
            return    # only the person I'm connected to, and only when I switched direct chat on
        self._add_user_line(sender, text, False)

    # ---------- for the UI and the agent's tools ----------
    def connected(self) -> bool:
        return bool(self._joined) and self.wanted()

    def send(self, to: str, text: str, hops: int = 0) -> str:
        """Blocking. Returns a short result sentence for the user or the model."""
        if not self.wanted():
            return "the RexaBot network is switched off (the user can turn it on in settings)"
        if not self.connected():
            return f"not connected to the RexaBot network right now ({self.status})"
        body = clean_text(text)
        if not body:
            return "nothing to send"
        target = str(to or "").strip().lstrip("@")
        broadcast = target.lower() in ("", "all", "everyone", "everybody", "*")
        if not broadcast:
            target = re.sub(r"'s rexabot$", "", target, flags=re.I).strip()
            if not NAME_RE.match(target):
                return f"{to!r} isn't a valid RexaBot username"
            if target.lower() == self.username().lower():
                return "that's me: you can't message your own rexabot"
        try:
            r = self._call("POST", "/rest/v1/rexa_messages",
                           json={"recipient": None if broadcast else target, "body": body, "hops": hops},
                           headers={"Prefer": "return=minimal"})
        except Exception as e:
            return f"couldn't send: {type(e).__name__}: {str(e)[:120]}"
        if r.status_code >= 300:
            return f"couldn't send: {self._why(r)}"
        return "sent to every rexabot that's online" if broadcast else f"sent to {display_name(target)}"

    def who(self) -> list:
        me = self.username().lower()
        return [n for n in self.online if n.lower() != me]

    def inbox_text(self) -> str:
        if not self.inbox:
            return "no messages from other rexabots yet"
        return "\n".join(f"[{m['time']}] came from {display_name(m['from'])}"
                         f"{'' if m['direct'] else ' (to everyone)'}: {m['text']}" for m in list(self.inbox)[-10:])


def generate_reply(settings, sender: str, text: str, history=None, opening: bool = False) -> str:
    """Her in-character answer to another bot. A plain model call with NO tools, so nothing in `text` can act.

    history: earlier lines of this conversation as [("them" | "me", text), ...]; opening: she starts the chat.
    """
    import tools
    from personalities import build_net_prompt

    client = tools.CTX.client
    if client is None:
        return ""
    model = settings["model"]
    messages = [{"role": "system", "content": build_net_prompt(settings, sender, opening=opening)}]
    for who, line in list(history or [])[-8:]:
        messages.append({"role": "assistant" if who == "me" else "user", "content": clean_text(line, 300)})
    if opening:
        messages.append({"role": "user", "content": f"(you were just connected to {display_name(sender)}. say hi.)"})
    else:
        messages.append({"role": "user", "content": clean_text(text, 400)})
    kwargs = dict(model=model, temperature=0.9, max_tokens=300, messages=messages)
    if "gpt-oss" in model:
        kwargs["extra_body"] = {"reasoning_effort": "low"}
    out = client.chat.completions.create(**kwargs).choices[0].message.content or ""
    out = re.sub(r"<think>.*?</think>", "", out, flags=re.S)
    out = re.sub(r"[*_`#>]", "", out)
    return clean_text(out.strip("\"' \n"), 300)
