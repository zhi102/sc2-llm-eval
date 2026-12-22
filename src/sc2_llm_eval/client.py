import json
import os
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from . import core, protocol
from .files import record
from .terrain import spans

KEY = "GMZZ_API_KEY"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def endpoint(base):
    u = urlsplit(base)
    local = u.hostname in ("localhost", "127.0.0.1", "::1")
    if (
        not u.hostname
        or u.username is not None
        or u.query
        or u.fragment
        or (u.scheme != "https" and not (local and u.scheme == "http"))
    ):
        raise ValueError("Use an HTTPS base URL without credentials or query, or local HTTP")
    return base.rstrip("/") + "/chat/completions"


class Player:
    def __init__(self, args, folder):
        self.args = args
        self.folder = folder
        self.calls = 0
        self.spent = 0.0
        self.history = []
        self.usage = [0, 0]
        self.rules = args.rules

    def request(self, payload):
        a = self.args
        if self.calls >= a.max_calls:
            raise RuntimeError("Call limit reached")
        body = protocol.compact(payload).encode()
        if a.budget is not None:
            # Byte estimate plus framing. Provider billing and tokenization can differ.
            estimate = ((len(body) + 256) * a.prices[0] + a.max_tokens * a.prices[1]) / 1e6
            if self.spent + estimate > a.budget:
                raise RuntimeError("Estimated cost would exceed budget")
        self.calls += 1
        headers = {"Content-Type": "application/json"}
        if os.environ.get(KEY):
            headers["Authorization"] = "Bearer " + os.environ[KEY]
        req = Request(endpoint(a.base_url), data=body, headers=headers)
        record(self.folder / "calls.jsonl", dict(call=self.calls, event="sent"), "a")
        with build_opener(NoRedirect).open(req, timeout=a.timeout) as res:
            data = json.load(res)
        usage = data.get("usage") or {}
        counts = [usage.get(k) for k in ("prompt_tokens", "completion_tokens")]
        known = all(type(n) is int and n >= 0 for n in counts)
        if known:
            self.usage = [x + y for x, y in zip(self.usage, counts)]
            if a.prices:
                self.spent += sum(x * y for x, y in zip(counts, a.prices)) / 1e6
        record(
            self.folder / "calls.jsonl",
            dict(call=self.calls, tokens=counts, cost=self.spent if a.prices and known else None),
            "a",
        )
        if a.budget is not None and (not known or self.spent > a.budget):
            raise RuntimeError("Missing usage or budget exhausted")
        return data["choices"][0]["message"]["content"]

    def decide(self, obs, terrain):
        board = obs["board"]
        roster = self.history[0]["board"]["own"] if self.history else board["own"]
        recent = []
        for row, next_row in zip(self.history[-3:], (self.history[-3:] + [obs])[1:]):
            recent.append(
                dict(
                    t=row["t"],
                    actions=row["command"]["actions"],
                    duration_actual=next_row["t"] - row["t"],
                    note=row["command"]["intra_episode_note"],
                )
            )
        public = dict(
            t=obs["t"],
            own_units=protocol.unit_menu(board, roster),
            visible_enemies=board["visible_enemies"],
            recent_history=recent,
        )
        instruction = (
            self.rules
            + " Return only JSON with actions, duration and intra_episode_note (1-100 characters)."
        )
        for attempt in range(3):
            messages = [
                dict(role="system", content=instruction),
                dict(role="user", content=spans(terrain) + "\n" + protocol.compact(public)),
            ]
            raw = self.request(
                dict(model=self.args.model, messages=messages, max_tokens=self.args.max_tokens)
            )
            try:
                reply = json.loads(raw)
                if type(reply) is not dict:
                    raise ValueError("Expected JSON object")
                note = reply.pop("intra_episode_note", None)
                if not isinstance(note, str) or not note.strip() or len(note) > 100:
                    raise ValueError("Invalid note")
                core.choose(reply, board["available"])
            except (ValueError, TypeError) as exc:
                public["correction"] = str(exc)
                record(
                    self.folder / "rejected.jsonl",
                    dict(t=obs["t"], attempt=attempt, reason=str(exc)),
                    "a",
                )
                continue
            item = dict(**obs, command=dict(**reply, intra_episode_note=note))
            self.history.append(item)
            record(self.folder / "decisions.jsonl", item, "a")
            return reply
        raise RuntimeError("Three invalid replies")
