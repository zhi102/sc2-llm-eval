import hashlib
import json
from pathlib import Path

from .protocol import compact


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def record(path, data, mode="w"):
    with path.open(mode, encoding="utf8") as f:
        print(compact(data), file=f)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def external(path):
    path = Path(path).resolve()
    spec = read(path)
    name = spec["stem"]
    if (
        not name.isidentifier()
        or spec.get("format") != "stratagemdsl.sc2te-scenario.v1"
        or spec["map"]["file"] != name + ".SC2Map"
    ):
        raise ValueError("Expected a valid SC2TE spec with a sibling .SC2Map")
    binary = path.with_name(name + ".SC2Map").read_bytes()
    if digest(binary) != spec["map"]["sha256"]:
        raise ValueError("External map checksum mismatch")
    env = spec["env"]
    if (
        spec["map"].get("oracle")
        or spec["map"].get("gameover")
        or env.get("termination", "intent") not in ("intent", "army", "combat_win")
        or any(type(v) is not int or v < 1 for v in (env["limit"], env.get("step_mul", 8)))
    ):
        raise ValueError("Use an ordinary SC2TE map with intent, army or combat_win termination")
    if env.get("termination", "intent") == "intent" and not spec.get("intent", {}).get("success"):
        raise ValueError("Missing intent success condition")
    summary(spec)
    return spec, binary


def summary(spec):
    dims = spec["sizes"]
    slots = {"n_agents": 0, "n_enemies": 0, "n_ally_assets": 0}
    for force in spec["forces"]:
        if (
            force["side"] not in ("ally", "enemy")
            or type(force["count"]) is not int
            or force["count"] < 0
        ):
            raise ValueError("Invalid force")
        key = (
            "n_enemies"
            if force["side"] == "enemy"
            else ("n_agents" if force["controlled"] else "n_ally_assets")
        )
        slots[key] += force["count"]
    if any(dims.get(key, 0) != count for key, count in slots.items()):
        raise ValueError("Declared slots do not match scenario forces")
    for key in ("n_agents", "n_enemies"):
        if type(dims[key]) is not int or dims[key] < 1:
            raise ValueError(f"Invalid {key}")
    for key in ("width", "height"):
        if type(spec["map"][key]) is not int or spec["map"][key] < 1:
            raise ValueError("Invalid map dimensions")
    return dict(
        scenario=spec["stem"],
        slots=dims["n_agents"],
        enemies=dims["n_enemies"],
        termination=spec["env"].get("termination", "intent"),
        limit=spec["env"]["limit"],
        step_mul=spec["env"].get("step_mul", 8),
        map_sha256=spec["map"]["sha256"],
    )


def rules(spec, objective):
    objective = objective or spec.get("public_objective")
    if not isinstance(objective, str) or not objective.strip():
        raise ValueError("Set --objective to the public objective")
    s = summary(spec)
    return (
        f"{objective} Limit {s['limit']} steps, {s['step_mul']} game loops per step. "
        f"Choose one legal action ID for each of the {s['slots']} slots in order. "
        "Inactive slots use 0. Duration 1 to 12 steps, interrupted on public events. "
        "Terrain rows y:x-ranges, east +x, north +y. attack_unit_N targets enemy N. "
        "attack_move_group_N uses the environment group center, possibly outside sight."
    )
