"""Local sub-agent console. Only the public screen crosses the player boundary."""

import json
import os
import re
import tempfile
import time
from pathlib import Path

from . import core, protocol
from .terrain import spans


def screen(board, history, summary, base):
    menu = protocol.unit_menu(board, history[0]["board"]["own"] if history else board["own"])

    def unit(k, u):
        x, y = u["xy"]
        shield = f" shield={round(u['shield_fraction'] * 100)}%" if "shield_fraction" in u else ""
        return f"{k}{u['kind']}({x:.1f},{y:.1f}){round(u['hp_fraction'] * 100)}%" + shield

    text = "" if history else summary + "\n"
    text += "own " + " ".join(
        unit(k, u) + menu[k].get("state", "") for k, u in board["own"].items()
    )
    text += "\nenemy " + (" ".join(unit(k, u) for k, u in board["visible_enemies"].items()) or "-")
    masks, legal = {}, {}
    for k, row in menu.items():
        actions = row.get("legal", {"0": "dead"})
        masks.setdefault(tuple(actions), []).append(k)
        legal.update(actions)
    sep = "," if len(menu) > 10 else ""
    text += "\nlegal " + " ".join(sep.join(v) + "=" + ",".join(a) for a, v in masks.items())
    text += "\n" + " ".join(
        k + ":" + v for k, v in legal.items() if not history or base.get(k) != v
    )
    if not history:
        base.update(legal)
    return text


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


def turn(box, tag, numbers, wait=10):
    def current():
        return json.loads((box / "screen").read_text())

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
            return "Submitted. Read the screen again."
    elif numbers:
        raise ValueError("Missing turn ID")
    return s["id"] + " " + s["text"]


class LocalPlayer:
    def __init__(self, box, folder, game, summary):
        self.box, self.folder, self.game, self.summary = box, folder, game, summary
        self.history, self.base, self.calls = [], {}, 0

    def decide(self, obs, terrain):
        board = obs["board"]
        if not self.history:
            publish(self.box / "terrain", spans(terrain).encode("ascii"))
        text = screen(board, self.history, self.summary, self.base)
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
                    raise ValueError("Expected duration and actions")
                cmd = dict(duration=row[0], actions=row[1:])
                core.choose(cmd, board["available"])
            except ValueError as exc:
                error = f"Rejected ({exc}). Time unchanged. "
                with (self.folder / "rejected.jsonl").open("a") as log:
                    print(json.dumps(dict(id=tag, reason=str(exc))), file=log)
                attempt += 1
                continue
            item = dict(**obs, command=cmd)
            self.history.append(item)
            with (self.folder / "decisions.jsonl").open("a") as log:
                print(protocol.compact(item), file=log)
            show(self.box, "waiting", "Waiting for next observation.")
            return cmd
