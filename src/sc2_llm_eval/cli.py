"""Offline scenario and archive checks, with optional live SC2 players."""

import argparse
import json
import math
import os
from pathlib import Path
from zipfile import BadZipFile

from . import client, console
from .audit import score
from .files import external, record, rules, summary


def parser():
    p = argparse.ArgumentParser(prog="sc2-eval", description=__doc__)
    sub = p.add_subparsers(dest="mode", required=True)
    for name in ("check", "score", "run", "subagent"):
        a = sub.add_parser(name)
        a.add_argument("--spec", type=Path, required=True)
        if name == "check":
            continue
        if name == "score":
            a.add_argument("archive", type=Path)
            a.add_argument("--log", type=Path)
            continue
        a.add_argument("--out", type=Path, required=True)
        a.add_argument("--seed", type=int, default=1)
        a.add_argument("--native-replay", action="store_true")
        a.add_argument("--objective")
        if name == "subagent":
            a.add_argument("--box", type=Path, required=True)
            continue
        a.add_argument("--games", type=int, choices=range(1, 6), default=1,
                         help="Consecutive games using seeds seed, seed+1, ...; calls and budget shared")
        a.add_argument("--context", choices=("recent", "session"),
                         help="Recent decisions or full public conversation (default for multiple games)")
        a.add_argument("--model", default=os.getenv("GMZZ_MODEL"))
        a.add_argument("--base-url", default=os.getenv("GMZZ_BASE_URL"))
        a.add_argument("--max-calls", type=int, default=50)
        a.add_argument("--max-tokens", type=int, default=512)
        a.add_argument("--timeout", type=int, default=90)
        a.add_argument("--prices", type=float, nargs=2)
        a.add_argument("--budget", type=float)
    a = sub.add_parser("turn")
    a.add_argument("--box", type=Path, required=True)
    a.add_argument("tag", nargs="?")
    a.add_argument("numbers", type=int, nargs="*")
    return p


def live(a, spec):
    from .runtime import run

    if not 0 <= a.seed < 2**31:
        raise ValueError("Invalid seed")
    a.rules = rules(spec, a.objective)
    a.out = a.out.resolve()
    local = a.mode == "subagent"
    if local:
        a.box = a.box.resolve()
        if a.out == a.box or a.out in a.box.parents or a.box in a.out.parents or a.box.exists():
            raise ValueError("Use separate new public and private directories")
    else:
        a.context = a.context or ("session" if a.games > 1 else "recent")
        if a.seed + a.games > 2**31:
            raise ValueError("Game seed outside [0, 2**31)")
        if a.games > 1 and a.context != "session":
            raise ValueError("Multiple games require --context session")
        if not a.model or not a.base_url:
            raise ValueError("Provide a model and base URL")
        client.endpoint(a.base_url)
        if not os.getenv(client.KEY) and client.urlsplit(a.base_url).hostname not in (
            "localhost",
            "127.0.0.1",
            "::1",
        ):
            raise ValueError("Set GMZZ_API_KEY")
        if min(a.timeout, a.max_calls, a.max_tokens) < 1 or a.timeout > 600:
            raise ValueError("Invalid request limits")
        if a.prices and any(not math.isfinite(x) or x < 0 for x in a.prices):
            raise ValueError("Invalid prices")
        if a.budget is not None and (
            not math.isfinite(a.budget) or a.budget <= 0 or not a.prices or not sum(a.prices)
        ):
            raise ValueError("Supply valid --budget and --prices")
    if not os.environ.get("SC2PATH") or not Path(os.environ["SC2PATH"]).is_dir():
        raise ValueError("Set SC2PATH before starting a live game")
    a.out.mkdir(parents=True, mode=0o700)
    record(
        a.out / "config.json",
        dict(
            **({} if local else dict(games=a.games, context=a.context)),
            scenario=spec["stem"],
            mode=a.mode,
            seed=a.seed,
            objective=a.rules,
            model=getattr(a, "model", None),
            native_replay=a.native_replay,
        ),
    )
    if local:
        a.box.mkdir(parents=True, mode=0o700)
        task = console.task_text(spec, 1, a.objective or spec.get("public_objective"))
        console.publish(a.box / "task", task.encode("utf8"), exclusive=True)
        console.show(a.box, "waiting", "Waiting for initial state")
        player = console.LocalPlayer(a.box, a.out, 1, a.rules)
    elif a.context == "session":
        return run_session(a, spec, run)
    else:
        player = client.Player(a, a.out)
    try:
        result = run(a, spec, player)
    except BaseException:
        if local:
            console.show(a.box, "closed", "Session interrupted")
        raise
    if local:
        console.show(a.box, "end", f"{result['outcome']} t={result['steps']}")
    return result


def run_session(a, spec, run):
    root = a.out
    player = client.SessionPlayer(a, root)
    results = []
    previous = ""
    try:
        for game in range(1, a.games + 1):
            folder = root if a.games == 1 else root / str(game)
            if a.games > 1:
                folder.mkdir()
            current = argparse.Namespace(**vars(a))
            current.seed += game - 1
            current.out = folder
            player.begin(folder, game, previous)
            result = run(current, spec, player)
            results.append(result)
            previous = f"Game {game} {result['outcome']} t={result['steps']}.\n"
        return results[0] if a.games == 1 else results
    finally:
        record(root / "usage.json", dict(calls=player.calls, reported_tokens=player.usage,
               estimated_cost=player.spent if a.prices else None))


def main():
    p = parser()
    a = p.parse_args()
    try:
        if a.mode == "turn":
            print(console.turn(a.box, a.tag, a.numbers))
            return
        spec, _ = external(a.spec)
        result = summary(spec)
        if a.mode == "score":
            result = score(a.archive, spec, a.log)
        elif a.mode != "check":
            result = live(a, spec)
        print(json.dumps(result, ensure_ascii=False))
    except (ValueError, KeyError, OSError, RuntimeError, ImportError, BadZipFile) as exc:
        p.error(str(exc))
