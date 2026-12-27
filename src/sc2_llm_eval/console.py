"""Local sub-agent console. Only the public screen crosses the player boundary."""

import json
import os
import re
import tempfile
import time
from pathlib import Path

from . import language, legacy, protocol
from .observation import depot_state
from .prompts import task_text as task_text
from .terrain import describe


def screen(board, history=None, summary="", base=None):
    """Live players pass only board. Historical audits pass the original four arguments."""
    if history is not None:
        return legacy.screen(board, history, summary, base)

    def unit(name, u):
        x, y = u["xy"]
        shield = f" shield={u['shield_fraction'] * 100:g}%" if "shield_fraction" in u else ""
        return f"{name} {u['kind']} ({x:g},{y:g}) hp={u['hp_fraction'] * 100:g}%{shield}"

    lines = ["[own]"]
    groups = {}
    for i, mask in enumerate(board["available"]):
        slot = f"U{i}"
        u = board["own"].get(str(i))
        detail = unit(slot, u) if u else f"{slot} inactive"
        if u and u["kind"] == "SupplyDepot":
            detail += " inferred=" + depot_state(board, str(i))
        lines.append(detail)
        groups.setdefault(tuple(mask), []).append(slot)

    lines.append("[enemy]")
    enemies = board["visible_enemies"]
    lines.extend([unit("E" + k, u) for k, u in enemies.items()] or ["-"])
    lines.append("[legal]")
    names = protocol.labels(board)
    for mask, slots in groups.items():
        lines.append(",".join(slots) + " | " + " ".join(names[a] for a in mask))
    return "\n".join(lines)


def publish(path, data, exclusive=False):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
    temp = Path(f.name)
    try:
        if exclusive:
            os.link(temp, path)
        else:
            temp.replace(path)
    finally:
        if temp.exists():
            temp.unlink()


def show(box, tag, text):
    publish(box / "screen", json.dumps(dict(id=tag, text=text), ensure_ascii=False).encode())


def parse_orders(parts):
    if not parts:
        return []
    if len(parts) < 2 or not re.fullmatch(r"[0-9]{1,5}", parts[0]):
        raise ValueError("Expected duration followed by orders")
    if all(re.fullmatch(r"[0-9]{1,5}", part) for part in parts[1:]):
        return list(map(int, parts))
    if not all(protocol.ORDER.fullmatch(part) for part in parts[1:]):
        raise ValueError("Expected U0=stop style orders")
    return [int(parts[0]), *parts[1:]]


def box_language(box):
    path = box / "language"
    if not path.exists():
        return language.DEFAULT
    return language.validate(path.read_text(encoding="ascii").strip())


def turn(box, tag, numbers, wait=10):
    def current():
        return json.loads((box / "screen").read_text())

    if tag == "task" and not numbers:
        return (box / "task").read_text(encoding="utf8")
    s = current()
    if tag == "map" and not numbers:
        return (box / "terrain").read_text()
    if tag:
        if tag != s["id"] or not re.fullmatch(r"[1-9]\d*\.\d+\.\d+", tag):
            raise ValueError("Stale or inactive turn. Read the screen again.")
        if not numbers:
            raise ValueError("Send duration followed by one action per slot.")
        try:
            publish(box / ("reply-" + tag), json.dumps(numbers).encode(), exclusive=True)
        except FileExistsError:
            raise ValueError("Turn already submitted. Read the screen again.")
        until = time.monotonic() + wait
        while time.monotonic() < until:
            s = current()
            if s["id"] not in (tag, "waiting"):
                break
            time.sleep(0.05)
        if s["id"] == tag:
            return language.text(
                box_language(box),
                "Submitted. Read the screen again.",
                "Submitted。请重新读取局面。",
            )
    elif numbers:
        raise ValueError("Missing turn ID")
    return s["id"] + " " + s["text"]


class LocalPlayer:
    def __init__(self, box, folder, game, summary, lang=language.DEFAULT):
        self.box, self.folder, self.game, self.summary = box, folder, game, summary
        self.language = language.validate(lang)
        self.calls = 0

    def decide(self, obs, terrain):
        board = obs["board"]
        text = screen(board)
        if obs["t"] == 0:
            publish(self.box / "terrain", describe(terrain).encode("ascii"))
            if self.summary:
                text = self.summary.strip() + "\n" + text
        deadline = time.monotonic() + 1100
        attempt = 0
        error = ""
        while True:
            tag = f"{self.game}.{obs['t']}.{attempt}"
            show(self.box, tag, error + text)
            path = self.box / ("reply-" + tag)
            while not path.exists():
                if time.monotonic() >= deadline:
                    raise TimeoutError("No valid command within turn deadline")
                time.sleep(0.05)
            self.calls += 1
            try:
                row = json.loads(path.read_text())
                if type(row) is not list or not row:
                    raise ValueError(
                        language.text(
                            self.language, "Expected duration and actions", "请提供持续步数和指令。"
                        )
                    )
                cmd = protocol.command(dict(duration=row[0], actions=row[1:]), board, self.language)
            except ValueError as exc:
                error = language.rejected(self.language, exc) + "\n"
                with (self.folder / "rejected.jsonl").open("a") as log:
                    print(json.dumps(dict(id=tag, reason=str(exc))), file=log)
                attempt += 1
                continue
            item = dict(**obs, command=cmd)
            with (self.folder / "decisions.jsonl").open("a") as log:
                print(protocol.compact(item), file=log)
            show(
                self.box,
                "waiting",
                language.text(self.language, "Waiting for next observation.", "等待下一个局面。"),
            )
            return cmd
