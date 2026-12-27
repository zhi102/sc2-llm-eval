"""Offline scenario and archive checks, with optional live SC2 players."""

import argparse
import json
import math
import os
from pathlib import Path
from zipfile import BadZipFile

from . import client, console, language, prompts, schedule
from .audit import score
from .files import digest, external, record, summary


def parser():
    p = argparse.ArgumentParser(prog="sc2-eval", description=__doc__)
    sub = p.add_subparsers(dest="mode", required=True)
    for name in ("check", "score", "run", "subagent"):
        a = sub.add_parser(name)
        source = a.add_mutually_exclusive_group(required=True)
        source.add_argument("--spec", type=Path, help="One SC2TE scenario")
        if name != "score":
            source.add_argument(
                "--schedule", type=Path, help="Ordered JSON list of levels and seeds"
            )
            a.add_argument(
                "--language",
                "--lang",
                choices=language.LANGUAGES,
                help="Player instructions and objective language (overrides schedule, default en)",
            )
        if name == "check":
            continue
        if name == "score":
            a.add_argument("archive", type=Path)
            a.add_argument("--log", type=Path)
            continue
        a.add_argument("--out", type=Path, help="New private directory for live games or probes")
        a.add_argument(
            "--print-task", action="store_true", help="Print player instructions offline"
        )
        a.add_argument("--seed", type=int, help="First game seed with --spec (default 1)")
        a.add_argument("--native-replay", action="store_true")
        a.add_argument("--objective")
        a.add_argument(
            "--games", type=int, choices=range(1, 6), help="Game count with --spec (default 1)"
        )
        a.add_argument("--seed-step", type=int, help="Seed increment with --spec (default 1)")
        if name == "subagent":
            a.add_argument("--briefing", default="", help="Additional public first-screen text")
            a.add_argument("--box", type=Path, help="New public directory for live games")
            continue
        a.add_argument(
            "--context",
            choices=("recent", "session"),
            help="Recent decisions or full public conversation (default for multiple games)",
        )
        a.add_argument("--prior", type=Path, help="Public experience text for the API player")
        a.add_argument(
            "--token-field", choices=("max_tokens", "max_completion_tokens"), default="max_tokens"
        )
        a.add_argument(
            "--probe", type=Path, help="Send one request using a recorded public game directory"
        )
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
    a.add_argument("orders", nargs="*", help="Duration followed by U0=stop style orders")
    return p


def prepare_schedule(a):
    for field in ("seed", "seed_step", "games", "objective", "probe"):
        if getattr(a, field, None) is not None:
            raise ValueError(f"--schedule cannot be combined with --{field.replace('_', '-')}")
    if getattr(a, "context", None) == "recent":
        raise ValueError("--schedule requires --context session")
    plan = schedule.load(a.schedule, a.language)
    a.language = plan[0].language
    a.games = len(plan)
    if a.mode == "run":
        a.context = "session"
    return plan


def live(a, spec, plan=None):
    from .runtime import run

    a.language = a.language or language.DEFAULT
    if plan is None:
        a.games = a.games or 1
        a.seed = 1 if a.seed is None else a.seed
        a.seed_step = 1 if a.seed_step is None else a.seed_step
        if a.seed_step < 1 or not 0 <= a.seed <= a.seed + (a.games - 1) * a.seed_step < 2**31:
            raise ValueError("Invalid seed")
        a.objective = language.objective_text(
            a.objective or spec.get("public_objective"), a.language
        )
    a.rules = task(a, spec)
    if not a.out:
        raise ValueError("Set --out for a live game or probe")
    a.out = a.out.resolve()
    local = a.mode == "subagent"
    if local:
        if not a.box:
            raise ValueError("Set --box for a live subagent game")
        a.box = a.box.resolve()
        if a.out == a.box or a.out in a.box.parents or a.box in a.out.parents or a.box.exists():
            raise ValueError("Use separate new public and private directories")
    else:
        if a.probe:
            if a.games != 1 or a.native_replay or a.context == "session":
                raise ValueError("Use --probe with one recent-context API request only")
            a.max_calls = 1
        a.context = context(a)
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
    if not getattr(a, "probe", None) and (
        not os.getenv("SC2PATH") or not Path(os.environ["SC2PATH"]).is_dir()
    ):
        raise ValueError("Set SC2PATH before starting a live game")
    a.out.mkdir(parents=True, mode=0o700)
    config = dict(
        games=a.games,
        context=getattr(a, "context", None),
        briefing=getattr(a, "briefing", None),
        mode=a.mode,
        prompt_version=prompts.VERSION,
        language=a.language,
        model=getattr(a, "model", None),
        native_replay=a.native_replay,
    )
    if plan is None:
        config.update(
            seed=a.seed,
            seed_step=a.seed_step,
            scenario=spec["stem"],
            objective=a.objective,
        )
    else:
        config["schedule"] = schedule.describe(plan)
    record(a.out / "config.json", config)
    payload = a.rules.encode("utf8")
    (a.out / "task.txt").write_bytes(payload)
    record(
        a.out / "task.json",
        dict(version=prompts.VERSION, language=a.language, sha256=digest(payload)),
    )
    if local:
        a.box.mkdir(parents=True, mode=0o700)
        console.publish(a.box / "language", a.language.encode("ascii"), exclusive=True)
        console.publish(a.box / "task", payload, exclusive=True)
        console.show(
            a.box,
            "waiting",
            language.text(a.language, "Waiting for first observation.", "等待首个局面。"),
        )
    elif a.context == "recent":
        player = client.Player(a, a.out)
        try:
            if a.probe:
                with (a.probe / "decisions.jsonl").open() as log:
                    first = json.loads(next(log, "{}"))
                terrain = json.loads((a.probe / "terrain.json").read_text())
                return player.decide(dict(t=first["t"], board=first["board"]), terrain)
            return run(a, spec, player)
        finally:
            usage(a, player)
    return run_session(a, spec, run, plan)


def context(a):
    multiple = (a.games or 1) > 1
    value = a.context or ("session" if multiple else "recent")
    if multiple and value != "session":
        raise ValueError("Multiple games require --context session")
    return value


def task(a, spec):
    lang = a.language or language.DEFAULT
    if a.mode == "subagent":
        return prompts.task_text(spec, a.games or 1, a.objective, lang)
    prior = a.prior.read_text(encoding="utf8").strip() if a.prior else ""
    if len(prior) > 500:
        raise ValueError("Prior exceeds 500 characters")
    return prompts.api_task(spec, a.games or 1, a.objective, context(a), prior, lang)


def run_session(a, spec, run, plan=None):
    a.language = getattr(a, "language", None) or language.DEFAULT
    root = a.out
    local = a.mode == "subagent"
    player = None if local else client.SessionPlayer(a, root)
    results = []
    previous = ""
    try:
        for game in range(1, a.games + 1):
            folder = root if a.games == 1 and plan is None else root / str(game)
            current = argparse.Namespace(**vars(a))
            current.out = folder
            current_spec = spec
            intro = previous
            if plan is None:
                current.seed += (game - 1) * a.seed_step
            else:
                entry = plan[game - 1]
                entry.verify()
                current_spec = entry.spec
                current.spec = entry.path
                current.seed = entry.seed
                current.objective = entry.objective
                intro += prompts.briefing(current_spec, entry.objective, game, local, a.language)
            if folder != root:
                folder.mkdir()
            if local:
                player = console.LocalPlayer(a.box, folder, game, intro + a.briefing, a.language)
            else:
                player.begin(folder, game, intro)
            result = run(current, current_spec, player)
            results.append(result)
            label = language.text(a.language, f"Game {game}", f"第 {game} 局")
            line = f"{label} {result['outcome']} t={result['steps']}."
            previous = previous + line + " " if local else line + "\n"
        if local:
            console.show(a.box, "end", previous)
        return results[0] if a.games == 1 and plan is None else results
    except BaseException:
        if local:
            console.show(
                a.box, "closed", language.text(a.language, "Session interrupted.", "会话中断。")
            )
        raise
    finally:
        if not local:
            usage(a, player)


def usage(a, player):
    record(
        a.out / "usage.json",
        dict(
            calls=player.calls,
            reported_tokens=player.usage,
            estimated_cost=player.spent if a.prices else None,
        ),
    )


def main():
    p = parser()
    a = p.parse_args()
    try:
        if a.mode == "turn":
            print(console.turn(a.box, a.tag, console.parse_orders(a.orders)))
            return
        plan = None
        if getattr(a, "schedule", None):
            if a.mode == "check":
                print(
                    json.dumps(
                        schedule.describe(schedule.load(a.schedule, a.language)),
                        ensure_ascii=False,
                        indent=2,
                    )
                )
                return
            plan = prepare_schedule(a)
            spec = None
        else:
            spec, _ = external(a.spec)
        if getattr(a, "print_task", False):
            print(task(a, spec))
            return
        if a.mode == "score":
            result = score(a.archive, spec, a.log)
        elif a.mode == "check":
            result = summary(spec)
            if spec.get("public_objective") is not None:
                result["language"] = a.language or language.DEFAULT
                result["objective"] = language.objective_text(
                    spec["public_objective"], result["language"]
                )
        else:
            result = live(a, spec, plan)
        print(json.dumps(result, ensure_ascii=False))
    except (ValueError, KeyError, OSError, RuntimeError, ImportError, BadZipFile) as exc:
        p.error(str(exc))
