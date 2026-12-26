"""Private, ordered SC2 sessions. Resolve and check the entire schedule before play."""

import json
from dataclasses import dataclass
from pathlib import Path

from .files import external, summary


@dataclass(frozen=True)
class Game:
    level: str
    seed: int
    path: Path
    spec: dict
    objective: str

    def describe(self, number):
        return dict(
            game=number,
            level=self.level,
            seed=self.seed,
            spec=str(self.path),
            objective=self.objective,
            **summary(self.spec),
        )

    def verify(self):
        # The bridge reopens files every game, possibly long after initial validation.
        current, _ = external(self.path)
        if current != self.spec:
            raise ValueError(f"Level {self.level!r} changed after schedule validation")


def _unique(pairs):
    obj = {}
    for k, v in pairs:
        if k in obj:
            raise ValueError(f"Duplicate schedule key {k!r}")
        obj[k] = v
    return obj


def load(path):
    path = Path(path).resolve()
    raw = json.loads(path.read_text(encoding="utf8"), object_pairs_hook=_unique)
    if not isinstance(raw, dict) or set(raw) != {"levels", "games"}:
        raise ValueError("Expected a schedule with levels and games")
    levels, games = raw["levels"], raw["games"]
    if not isinstance(levels, dict) or not levels or not isinstance(games, list) or not games:
        raise ValueError("Expected a nonempty levels object and a nonempty games array")

    resolved = {}
    for name, level in levels.items():
        if (
            not name.strip()
            or not isinstance(level, dict)
            or set(level) - {"spec", "objective"}
            or not isinstance(level.get("spec"), str)
            or not level["spec"].strip()
        ):
            raise ValueError(f"Level {name!r} requires spec and optionally objective")
        source = (path.parent / level["spec"]).resolve()
        try:
            spec, _ = external(source)
        except (KeyError, ValueError, OSError, TypeError, AttributeError) as exc:
            raise ValueError(f"Level {name!r} ({source}): {exc}") from exc
        objective = level.get("objective", spec.get("public_objective"))
        if not isinstance(objective, str) or not objective.strip():
            raise ValueError(f"Level {name!r} needs objective or spec.public_objective")
        resolved[name] = source, spec, objective

    result = []
    for i, row in enumerate(games, 1):
        if not isinstance(row, dict) or set(row) != {"level", "seed"}:
            raise ValueError(f"Game {i} requires level and seed")
        name, seed = row["level"], row["seed"]
        if not isinstance(name, str) or name not in resolved:
            raise ValueError(f"Game {i} refers to unknown level {name!r}")
        if type(seed) is not int or not 0 <= seed < 2**31:
            raise ValueError(f"Game {i} seed must be an integer from 0 to {2**31 - 1}")
        result.append(Game(name, seed, *resolved[name]))
    return result


def describe(games):
    return [game.describe(i) for i, game in enumerate(games, 1)]
