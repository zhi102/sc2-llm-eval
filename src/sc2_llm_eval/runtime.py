"""Explicit game boundary. Importing this module never starts SC2."""

import json

from .core import choose
from .files import digest, record
from .observation import interrupts, project


def drive(env, player):
    obs, _ = env.reset()
    info = json.loads(json.dumps(env.get_env_info()))
    limit = env.spec.env["limit"]
    if info["episode_limit"] != limit or env._step_mul != env.spec.env.get("step_mul", 8):
        raise ValueError("Runtime limits differ from scenario")
    terrain = ["".join("1" if c else "0" for c in row) for row in env.pathing_grid.T]
    previous = None
    left = 0
    actions = ()
    for tick in range(limit):
        scales = dict(
            width=int(env.map_x),
            height=int(env.map_y),
            sight=[float(env.unit_sight_range(i)) for i in range(env.n_agents)],
            region=float(max(env.max_distance_x, env.max_distance_y) or 1),
        )
        board = project(obs, env.get_avail_actions(), info, scales)
        env._archive.writestr(f"projection/{tick:04}.json", json.dumps(scales))
        if not left or interrupts(previous, board, actions):
            reply = player.decide(dict(t=tick, board=board), terrain)
            actions, left = choose(reply, board["available"])
        _, done, result = env.step(list(actions))
        if done:
            return tick + 1, result
        previous = board
        left -= 1
        obs = env.get_obs()
    raise RuntimeError("Environment did not terminate at its configured limit")


def run(args, spec, player):
    from smac.env.sc2_tactics.stratagem.spec import ScenarioSpec

    from .audit import score
    from .capture import CapturedEnv
    from .native import save_native

    scenario = ScenarioSpec.load(str(args.spec))
    scenario.map_path = args.spec.resolve().with_name(spec["map"]["file"])
    env = CapturedEnv(
        scenario=scenario,
        seed=args.seed,
        capture_dir=args.out / "episodes",
        termination=spec["env"].get("termination", "intent"),
        # Some bridge releases only read these options from constructor arguments.
        ability_actions=spec["env"].get("ability_actions", []),
        force_actions=spec["env"].get("force_actions", True),
        install_map=False,
        plan_tracking="off",
        reward_tuple=False,
        reward_sparse=True,
        reward_scale=False,
        reward_phase=0,
    )
    try:
        steps, result = drive(env, player)
        replay = {}
        if args.native_replay:
            path = args.out / (env.capture_id + ".SC2Replay")
            replay = save_native(env, path, steps * env._step_mul)
            replay["replay"] = path.name
        archive = args.out / "episodes" / (env.capture_id + ".zip")
        details = score(archive, spec, args.out / "decisions.jsonl")
        if details["steps"] != steps or details["success"] != bool(result["battle_won"]):
            raise ValueError("Archive and engine disagree")
        record(
            args.out / "terrain.json",
            ["".join("1" if c else "0" for c in row) for row in env.pathing_grid.T],
        )
        record(
            args.out / "result.json", {**details, **replay, "sha256": digest(archive.read_bytes())}
        )
        return details
    finally:
        env.close()
