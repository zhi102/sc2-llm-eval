"""Reconstruct local-v1 screens for exact comparisons with historical player journals."""

from .observation import depot_state


def screen(board, history, summary, base):
    def describe(a):
        verb = board["actions"][str(a)]
        if verb in ("move_to", "attack_to"):
            x, y = board["move_targets"][str(a)]
            return f"{verb}({x:g},{y:g})"
        return verb

    def unit(k, u):
        x, y = u["xy"]
        shield = f" shield={round(u['shield_fraction'] * 100)}%" if "shield_fraction" in u else ""
        return f"{k}{u['kind']}({x:.1f},{y:.1f}){round(u['hp_fraction'] * 100)}%" + shield

    text = "" if history else summary + "\n"
    text += "own " + " ".join(
        unit(k, u) + (depot_state(board, k) if u["kind"] == "SupplyDepot" else "")
        for k, u in board["own"].items()
    )
    text += "\nenemy " + (" ".join(unit(k, u) for k, u in board["visible_enemies"].items()) or "-")
    masks, legal = {}, {}
    for i, row in enumerate(board["available"]):
        k = str(i)
        actions = {str(a): describe(a) for a in row} if k in board["own"] else {"0": "dead"}
        masks.setdefault(tuple(actions), []).append(k)
        legal.update(actions)
    sep = "," if len(board["available"]) > 10 else ""
    text += "\nlegal " + " ".join(sep.join(v) + "=" + ",".join(a) for a, v in masks.items())
    text += "\n" + " ".join(
        k + ":" + v for k, v in legal.items() if not history or base.get(k) != v
    )
    if not history:
        base.update(legal)
    return text
