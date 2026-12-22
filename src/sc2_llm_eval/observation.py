"""Stateless projection for SC2TE local observations.

Uses only current observations, masks, public dimensions and coordinate scales.
No global state, environment object, file access, model API, prompts or history.
"""

import math


def unit(bits, hp, x, y, kinds):
    if sorted(bits) != [0] * (len(kinds) - 1) + [1] or not 0 < hp <= 1:
        raise ValueError("Unexpected unit encoding")
    return dict(kind=kinds[bits.index(1)], xy=[round(x, 3), round(y, 3)], hp_fraction=round(hp, 4))


def project(obs, available, info, scales):
    """Translate local observations only. Action IDs stay in engine order."""
    n, e = info["n_agents"], info["n_enemies"]
    kinds, names = info["unit_families"], info["action_names"]
    comp = info["obs_component"]
    if len(comp) != 5 or len(names) != info["n_actions"] or len(set(names)) != len(names):
        raise ValueError("Unexpected interface layout")
    move, (ne, ew), (na, aw), (nr, rw), ow = comp
    es, own_shield = ew - 5 - len(kinds), ow - 3 - len(kinds)
    size = move + ne * ew + na * aw + nr * rw + ow
    if (
        ne != e
        or na != n - 1 + info.get("n_ally_assets", 0)
        or aw < 5 + len(kinds)
        or es not in (0, 1)
        or own_shield not in (0, 1)
        or rw != 3
        or size != info["obs_shape"]
        or len(obs) != n
        or len(available) != n
        or len(scales["sight"]) != n
    ):
        raise ValueError("Unsupported observation layout")
    verbs, destinations = [], {}
    simple = dict(
        move_north="north",
        move_south="south",
        move_east="east",
        move_west="west",
        depot_lower="lower",
        depot_raise="raise",
    )
    group = 0
    for i, name in enumerate(names):
        verb, _, target = name.partition(":")
        if verb in ("move_to", "attack_to"):
            r = info["regions"].index(target)
            if r >= nr:
                raise ValueError("Region actions require region observations")
            destinations[i] = move + ne * ew + na * aw + r * rw
        elif verb == "attack_force":
            verb = "attack_move_group_%d" % group
            group += 1
        elif verb == "attack" and target.startswith("enemy_"):
            verb = "attack_unit_" + target[6:]
        else:
            verb = simple.get(name, name)
        verbs.append(verb)
    own, visible, legal, points = {}, {}, [], {}
    for i, (row, mask) in enumerate(zip(obs, available)):
        if (
            len(row) != size
            or len(mask) != len(names)
            or not any(mask)
            or any(v not in (0, 1) for v in mask)
        ):
            raise ValueError("Unexpected frame layout")
        row = list(map(float, row))
        if not all(map(math.isfinite, row)):
            raise ValueError("Non-finite input")
        legal.append([a for a, v in enumerate(mask) if v])
        me = row[-ow:]
        if not me[0]:
            if legal[-1] != [0]:
                raise ValueError("Unexpected inactive agent")
            continue
        x = me[1 + own_shield] * scales["width"]
        y = me[2 + own_shield] * scales["height"]
        own[str(i)] = unit(me[3 + own_shield :], me[0], x, y, kinds)
        if own_shield:
            own[str(i)]["shield_fraction"] = round(me[1], 4)
        for j in range(e):
            start = move + j * ew
            enemy = row[start : start + ew]
            if enemy[4] > 0:
                sight = scales["sight"][i]
                visible[str(j)] = unit(
                    enemy[5 + es :], enemy[4], x + enemy[2] * sight, y + enemy[3] * sight, kinds
                )
                if es:
                    visible[str(j)]["shield_fraction"] = round(enemy[5], 4)
        for a, start in destinations.items():
            if mask[a]:
                points[str(a)] = [
                    round(x + row[start] * scales["region"], 3),
                    round(y + row[start + 1] * scales["region"], 3),
                ]
    menu = {str(a): verbs[a] for a in sorted({a for actions in legal for a in actions})}
    return dict(
        own=own, visible_enemies=visible, available=legal, actions=menu, move_targets=points
    )


def depot_state(board, index):
    verbs = {board["actions"][str(a)] for a in board["available"][int(index)]}
    if ("lower" in verbs) == ("raise" in verbs):
        return "unknown"
    return "raised" if "lower" in verbs else "lowered"


def interrupts(before, after, actions):
    """Only compare consecutive public observations. Shared by SC2 and audit."""
    if any(a not in mask for a, mask in zip(actions, after["available"])):
        return True
    for side in ("visible_enemies", "own"):
        if before[side].keys() != after[side].keys():
            return True
        for i, u in before[side].items():
            if any(
                u.get(k) != after[side][i].get(k)
                for k in ("hp_fraction", "shield_fraction", "kind")
            ):
                return True
            if side == "own" and u["kind"] == "SupplyDepot":
                if depot_state(before, i) != depot_state(after, i):
                    return True
    return False
