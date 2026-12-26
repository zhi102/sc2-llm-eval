"""Translate between explicit player orders and the engine's ordered action IDs."""

import json
import re
from collections import Counter

from .core import choose

# Tokens can cross the isolated turn tool as one argument. No paths or whitespace.
_LABEL = r"[A-Za-z0-9_.,:()+-]+"
ORDER = re.compile(r"U[0-9]+(?:,U[0-9]+)*=" + _LABEL + r"(?:@[0-9]+)?")


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _label(board, key, verb):
    if verb in ("move_to", "attack_to"):
        x, y = board["move_targets"][key]
        return f"{verb}({x:g},{y:g})"
    # The group number never denotes an individual enemy or reveals its centre.
    if verb.startswith("attack_move_group_"):
        verb = "attack_move_G" + verb[len("attack_move_group_") :]
    elif verb.startswith("attack_unit_"):
        verb = "attack_E" + verb[len("attack_unit_") :]
    else:
        verb = verb.replace(":ally_", ":U").replace(":enemy_", ":E")
    return verb if re.fullmatch(_LABEL, verb) else f"action_{key}"


def labels(board):
    """One reversible vocabulary for the current board, including coincident waypoints."""
    names = {int(k): _label(board, k, v) for k, v in board["actions"].items()}
    counts = Counter(names.values())
    return {i: name if counts[name] == 1 else f"{name}@{i}" for i, name in names.items()}


def orders(board, actions):
    """Describe a past validated action using its own board, never the latest menu."""
    names = labels(board)
    groups = {}
    for i, action in enumerate(actions):
        groups.setdefault(names[action], []).append(f"U{i}")
    return [",".join(slots) + "=" + name for name, slots in groups.items()]


def _resolve(board, groups):
    names = labels(board)
    menus = {f"U{i}": {names[a]: a for a in row} for i, row in enumerate(board["available"])}
    assigned = {}
    for group in groups:
        if not isinstance(group, str) or not ORDER.fullmatch(group):
            raise ValueError("每组按 U编号=动作名 填写。多个单位用逗号连接，组内无空格。")
        units, action = group.split("=")
        for unit in units.split(","):
            if unit not in menus:
                raise ValueError(f"没有己方槽位 {unit}，请使用 legal 左侧的编号。")
            if unit in assigned:
                raise ValueError(f"{unit} 重复下令，每个 U 只能出现一次。")
            if action not in menus[unit]:
                legal = " ".join(menus[unit])
                raise ValueError(f"{unit} 不能执行 {action}，本轮可选 {legal}")
            assigned[unit] = menus[unit][action]
    missing = [unit for unit in menus if unit not in assigned]
    if missing:
        raise ValueError("缺少指令 " + ",".join(missing))
    return [assigned[unit] for unit in menus]


def command(reply, board):
    """Accept named orders or legacy integer arrays. Store only canonical numeric commands."""
    if type(reply) is not dict or set(reply) != {"actions", "duration"}:
        raise ValueError("指令只应包含 actions 和 duration。")
    actions = reply["actions"]
    if not isinstance(actions, list):
        raise ValueError("actions 应为指令字符串数组。")
    if not actions or any(isinstance(a, str) for a in actions):
        reply = dict(reply, actions=_resolve(board, actions))
    choose(reply, board["available"])
    return reply
