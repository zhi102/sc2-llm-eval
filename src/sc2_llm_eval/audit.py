"""Verify an existing capture without starting a game or contacting an API."""

import json
from zipfile import ZipFile

from .core import choose
from .files import digest, summary
from .observation import project


def portable(spec):
    # Source and build directories are not part of a match.
    result = dict(spec)
    result.pop("source", None)
    result["map"] = {k: v for k, v in spec["map"].items() if k not in ("path", "base_map")}
    return result


def score(path, spec, log=None):
    expected = summary(spec)
    with ZipFile(path) as z:

        def load(name):
            return json.loads(z.read(name))

        files = set(z.namelist())
        if len(files) != len(z.namelist()) or z.testzip():
            raise ValueError("Duplicate entries or damaged archive")
        m = load("manifest.json")
        if (
            m["schema"] != "gmzz-episode-v2"
            or m["map_name"] != spec["stem"]
            or portable(load("scenario.json")) != portable(spec)
            or digest(z.read("map/" + spec["map"]["file"])) != expected["map_sha256"]
            or m["map_sha256"] != expected["map_sha256"]
        ):
            raise ValueError("Capture does not match the map and scenario")
        steps = m["decisions"]
        stride = expected["step_mul"]
        first = m["first_loop"]
        if (
            not 0 < steps <= expected["limit"]
            or m["step_mul"] != stride
            or m["last_loop"] != first + steps * stride
            or m["observation_count"] != steps * stride + 1
        ):
            raise ValueError("Invalid capture length")
        if (
            m["outcome"] not in ("success", "failure", "timeout", "draw")
            or (m["outcome"] == "success") != m["battle_won"]
        ):
            raise ValueError("Inconsistent outcome")
        required = {"game-info.pb", "engine.pb", "terrain.json", f"states/{steps:04}.json"}
        required.update(f"observations/{i:07}.pb" for i in range(first, m["last_loop"] + 1))
        if not required <= files:
            raise ValueError("Missing observations")
        history = []
        if log is not None:
            history = [json.loads(line) for line in log.read_text().splitlines()]
            if not history or history[0]["t"] != 0:
                raise ValueError("Expected a decision log starting at step zero")
        cursor = 0
        next_tick = 0
        projections = 0
        for t in range(steps):
            state = load(f"states/{t:04}.json")
            joint = load(f"decisions/{t:04}.json")["actions"]
            masks = state["available"]
            if len(masks) != expected["slots"] or any(
                f"{key}/{t:04}.pb" not in files for key in ("requests", "responses")
            ):
                raise ValueError(f"Incomplete step {t}")
            legal = [[a for a, v in enumerate(row) if v] for row in masks]
            choose(dict(actions=joint, duration=1), legal)
            if not history:
                continue
            if t == next_tick:
                item = history[cursor]
                cmd = item["command"]
                key = f"projection/{t:04}.json"
                if key in files:
                    board = project(state["obs"], masks, m["env_info"], load(key))
                    if item["board"] != board:
                        raise ValueError(f"Observation mismatch at {t}")
                    projections += 1
                actions, duration = choose(
                    dict(actions=cmd["actions"], duration=cmd["duration"]), legal
                )
                cursor += 1
                next_tick = history[cursor]["t"] if cursor < len(history) else steps
                if not t < next_tick <= min(steps, t + duration):
                    raise ValueError(f"Bad duration at {t}")
            if tuple(joint) != actions:
                raise ValueError(f"Action mismatch at {t}")
        if cursor != len(history):
            raise ValueError("Unused log entries")
        return dict(
            **expected,
            episode=m["episode"],
            seed=m["seed"],
            steps=steps,
            outcome=m["outcome"],
            success=m["battle_won"],
            logged_commands=cursor,
            checked_observations=projections,
        )
