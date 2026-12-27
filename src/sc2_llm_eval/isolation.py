"""Optional Codex app-server host. Only the turn tool is exposed to the player."""

import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

from . import console, language

tool = dict(
    type="function",
    name="turn",
    description=(
        "Pass an empty line to read the board or map to read terrain. To give orders, "
        "separate the turn ID, duration and U<number>=<action> groups with spaces."
    ),
    inputSchema={
        "type": "object",
        "properties": {"line": {"type": "string"}},
        "required": ["line"],
        "additionalProperties": False,
    },
)


class Host:
    def __init__(self):
        self.workspace = tempfile.TemporaryDirectory(prefix="sc2-player-")
        empty = Path(self.workspace.name)
        self.p = subprocess.Popen(
            ["codex", "app-server"],
            cwd=empty,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        self.i = 0
        try:
            self.call(
                "initialize",
                dict(
                    clientInfo=dict(name="battle_console", title="Battle", version="1.0"),
                    capabilities=dict(experimentalApi=True),
                ),
            )
            self.send(dict(method="initialized"))
        except BaseException:
            self.close()
            raise

    def send(self, o):
        print(json.dumps(o), file=self.p.stdin, flush=True)

    def read(self):
        return json.loads(self.p.stdout.readline())

    def call(self, method, params):
        self.i += 1
        self.send(dict(id=self.i, method=method, params=params))
        while True:
            r = self.read()
            if "id" in r and "method" in r:
                raise RuntimeError("Unexpected host request")
            if r.get("id") == self.i and "method" not in r:
                if "error" in r:
                    raise RuntimeError(r["error"])
                return r["result"]

    def start(self, model, *, box=None):
        self.language = language.DEFAULT if box is None else console.box_language(box)
        description = language.text(
            self.language,
            tool["description"],
            "line 传空字符串读局面，传 map 查地形。下令传回合标识、持续步数、U编号=动作名，各组用空格分隔。",
        )
        self.params = dict(
            config={"model_reasoning_effort": "medium"},
            baseInstructions=language.text(
                self.language, "You are a game player.", "你是一个游戏玩家。"
            ),
            developerInstructions=language.text(
                self.language,
                "Use only the turn tool. Read the current board before deciding each move.",
                "只用 turn 工具，每次读完局面再决定下一步。",
            ),
            model=model,
            ephemeral=True,
            isolatedDynamicTools=True,
            dynamicTools=[dict(tool, description=description)],
            environments=[],
            cwd=self.workspace.name,
            allowProviderModelFallback=False,
        )
        r = self.call("thread/start", self.params)
        if not (
            r.get("isolatedDynamicTools") is True
            and r["model"] == model
            and not r["instructionSources"]
            and r["reasoningEffort"] == "medium"
        ):
            raise RuntimeError("Host did not apply isolation or model settings")
        self.tid = r["thread"]["id"]
        return r

    def close(self):
        if self.p.poll() is None:
            self.p.terminate()
            try:
                self.p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.p.kill()
                self.p.wait()
        for stream in (self.p.stdin, self.p.stdout):
            if stream:
                stream.close()
        self.workspace.cleanup()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class Gate:
    def __init__(self, box, thread, turn):
        self.box = box
        self.thread = thread
        self.turn = turn
        self.seen = set()
        self.active = None
        self.done = False

    def invoke(self, p):
        if (
            not isinstance(p, dict)
            or self.done
            or p.get("threadId") != self.thread
            or p.get("turnId") != self.turn
            or p.get("tool") != "turn"
            or p.get("namespace") is not None
        ):
            raise PermissionError
        key = p.get("callId")
        if not isinstance(key, str) or not key or key in self.seen:
            raise PermissionError
        self.seen.add(key)
        args = p.get("arguments")
        if not isinstance(args, dict) or set(args) != {"line"}:
            raise ValueError
        s = args["line"]
        if not isinstance(s, str) or len(s) > 4096:
            raise ValueError
        tag = None
        nums = []
        if s == "map":
            if not self.active:
                raise ValueError
            return console.turn(self.box, "map", [])
        if s:
            tag, *values = s.split(" ")
            if self.active != tag or not values:
                raise ValueError
            nums = console.parse_orders(values)
            self.active = None
        answer = console.turn(self.box, tag, nums, wait=25)
        ident = answer.split(" ", 1)[0]
        if ident == "end":
            self.done = True
        self.active = ident if re.fullmatch(r"[1-9][0-9]*\.\d+\.\d+", ident) else None
        return answer


class Journal:
    def __init__(self, path):
        self.f = path.open("x", encoding="utf8")
        self.prev = "0" * 64
        self.n = 0

    def __call__(self, kind, content):
        event = dict(seq=self.n, kind=kind, body=content, ns=time.time_ns(), previous=self.prev)
        self.prev = hashlib.sha256(
            json.dumps(event, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
        print(
            json.dumps(dict(event, sha256=self.prev), ensure_ascii=False), file=self.f, flush=True
        )
        os.fsync(self.f.fileno())
        self.n += 1

    def close(self):
        self.f.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def run_turn(host, box, prompt, log):
    """Broker a single task until the environment publishes end and the host completes."""
    lang = console.box_language(box)
    if (box / "language").exists() and host.language != lang:
        raise ValueError("Player language differs from the box. Start a new Host with box=box.")
    request = dict(
        threadId=host.tid, input=[dict(type="text", text=prompt)], effort="medium", environments=[]
    )
    log("task", request)
    tid = host.call("turn/start", request)["turn"]["id"]
    gate = Gate(box, host.tid, tid)
    while True:
        msg = host.read()
        method = msg.get("method")
        p = msg.get("params", {})
        if method == "item/tool/call":
            log("call", p)
            try:
                ans = gate.invoke(p)
            except ValueError:
                ans = language.text(
                    lang,
                    "Rejected. Send an empty string to read the board, then use the current "
                    "turn ID, duration and U<number>=<action> groups.",
                    "Rejected. 传空字符串重读，再用当前标识、持续步数和 U编号=动作名 逐组下令。",
                )
            except PermissionError:
                if not gate.done:
                    raise
                ans = "end"
            result = dict(success=True, contentItems=[dict(type="inputText", text=ans)])
            log("result", result)
            host.send(dict(id=msg["id"], result=result))
        elif "id" in msg and method:
            raise RuntimeError("unexpected host permission request " + method)
        elif method == "item/completed":
            obj = p["item"]
            if obj["type"] == "agentMessage":
                log("assistant", obj)
            elif obj["type"] in (
                "commandExecution",
                "fileChange",
                "mcpToolCall",
                "webSearch",
                "collabAgentToolCall",
            ):
                raise RuntimeError("Unexpected capability")
        elif method == "turn/completed" and p["turn"]["id"] == tid:
            log("completed", dict(status=p["turn"]["status"], done=gate.done))
            if not gate.done or p["turn"]["status"] != "completed":
                raise RuntimeError(str(p["turn"].get("error"))[:220] + " ended early")
            break
        elif method == "error":
            raise RuntimeError("Player host reported an error")
