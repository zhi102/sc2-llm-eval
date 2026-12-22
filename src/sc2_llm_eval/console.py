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


def task_text(spec, games, objective):
    """Local task v1. Slot counts and public rules only. No paths, score or map identifiers."""
    env = spec["env"]
    slots = spec["sizes"]["n_agents"]
    if not objective:
        raise ValueError("A public objective is required")
    mechanics = ""
    if {"depot_lower", "depot_raise"} <= set(env.get("ability_actions", [])):
        mechanics = "补给站降下后地面单位可通过，升起时阻挡双方地面单位。\n"
    return (
        f"你是星际争霸 II 的一名玩家。目标是{objective.rstrip('。')}。\n"
        f"同一会话连续打 {games} 局。每局最多 {env['limit']} 步，每步 {env.get('step_mul', 8)} 游戏帧。可沿用自己的对局经验。\n"
        "只用指定的 turn 工具。空参数读取局面，参数 map 查看静态地形，不推进时间。\n"
        "横坐标向右增大，纵坐标向上增大。地形每行按 y 范围和可通行的 x 区间列出。\n"
        "own 为己方，enemy 为当前可见敌军。单位按编号、类型、坐标、生命百分比显示。离开视野不代表死亡。\n"
        "legal 按单位列出可选动作。等号左边是单位编号，右边是动作编号。动作含义见首屏和后续更新。\n"
        "noop 不下新指令，stop 停止，move_to 前往给定坐标，attack_unit_N 指定敌军，attack_move_group_N 为攻击移动。\n"
        + mechanics
        + f"在工具命令后依次加回合标识、持续步数（1 到 12）、按单位编号从 0 开始排列的 {slots} 个动作编号。阵亡填 0。\n"
        "回合标识为局号.步号.重试次数。每次只提交一次，局面变化可提前交回控制。读到新局面后再决定下一步。\n"
        "waiting 或 Submitted 时只重新读取。Rejected 时游戏时间不变，按新标识重交整组。end 时结束。\n"
        "不得批量下令、用程序做决策、查看其他文件、访问网络或获取外部提示。"
    )
