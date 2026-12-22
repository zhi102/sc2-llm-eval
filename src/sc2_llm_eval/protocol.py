import json

from .observation import depot_state


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def unit_menu(board, roster):
    def describe(a):
        verb = board["actions"][str(a)]
        if verb in ("move_to", "attack_to"):
            x, y = board["move_targets"][str(a)]
            return f"{verb}({x:g},{y:g})"
        # Group centres are dynamic and may contain invisible enemies.
        return verb

    own = {}
    for i, mask in enumerate(board["available"]):
        idx = str(i)
        u = board["own"].get(idx)
        if not u:
            own[idx] = dict(kind=roster.get(idx, {}).get("kind", "inactive"), status="DEAD")
            continue
        own[idx] = dict(
            kind=u["kind"],
            xy=u["xy"],
            hp=u["hp_fraction"],
            legal={str(a): describe(a) for a in mask},
        )
        if "shield_fraction" in u:
            own[idx]["shield"] = u["shield_fraction"]
        if u["kind"] == "SupplyDepot":
            own[idx]["state"] = depot_state(board, idx)
    return own
