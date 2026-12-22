import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from zipfile import ZipFile

from sc2_llm_eval import client, console, core, files, observation, runtime
from sc2_llm_eval.audit import score
from sc2_llm_eval.terrain import spans


def scenario():
    return dict(
        format="stratagemdsl.sc2te-scenario.v1",
        stem="demo",
        map=dict(file="demo.SC2Map", sha256=files.digest(b"demo"), width=12, height=8),
        env=dict(termination="army", limit=3, step_mul=8),
        sizes=dict(n_agents=1, n_enemies=1),
        forces=[
            dict(side="ally", controlled=True, count=1),
            dict(side="enemy", controlled=False, count=1),
        ],
    )


def info():
    return dict(
        n_agents=1,
        n_enemies=1,
        n_actions=3,
        action_names=["noop", "stop", "attack_force:private"],
        unit_families=["Roach"],
        obs_component=[4, [1, 6], [0, 6], [0, 3], 4],
        obs_shape=14,
        episode_limit=3,
    )


def obs(hp=1):
    return [[0] * 10 + [hp, 0.5, 0.5, 1]]


def board():
    return observation.project(
        obs(), [[0, 1, 1]], info(), dict(width=12, height=8, region=12, sight=[8])
    )


class Tests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.spec = self.root / "demo.sc2te.json"
        files.record(self.spec, scenario())
        (self.root / "demo.SC2Map").write_bytes(b"demo")

    def test_unregistered_map(self):
        self.assertEqual(files.external(self.spec)[0], scenario())
        (self.root / "demo.SC2Map").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            files.external(self.spec)

    def test_slot_counts(self):
        spec = scenario()
        spec["sizes"]["n_agents"] = 2
        with self.assertRaises(ValueError):
            files.summary(spec)

    def test_rectangular_terrain(self):
        self.assertEqual(spans(["011", "011", "100"]), "0-1:1-2\n2:0")
        with self.assertRaises(ValueError):
            spans(["0", "01"])

    def test_local_screen(self):
        text = console.screen(board(), [], "objective", {})
        self.assertNotIn("private", text)
        self.assertIn("attack_move_group_0", text)
        self.assertIn("6.0,4.0", text)

    def test_bad_inputs(self):
        for cmd in [
            dict(actions=[True], duration=1),
            dict(actions=[0], duration=1),
            dict(actions=[1], duration=13),
            dict(actions=[], duration=1),
        ]:
            with self.assertRaises(ValueError):
                core.choose(cmd, [[1, 2]])

    def test_turn(self):
        console.show(self.root, "1.0.0", "public")
        console.turn(self.root, "1.0.0", [1, 1], wait=0)
        with self.assertRaises(ValueError):
            console.turn(self.root, "1.0.0", [1, 1], wait=0)

    def test_api_retry(self):
        args = SimpleNamespace(rules="demo", model="fixture", max_tokens=128)
        player = client.Player(args, self.root)
        player.request = Mock(
            side_effect=["{}", json.dumps(dict(actions=[1], duration=1, intra_episode_note="ok"))]
        )
        result = player.decide(dict(t=0, board=board()), ["01"])
        self.assertEqual(result, dict(actions=[1], duration=1))
        self.assertEqual(player.request.call_count, 2)
        self.assertNotIn("private", str(player.request.call_args_list))

    def test_api_session(self):
        from sc2_llm_eval import cli

        args = SimpleNamespace(mode="run", seed_step=1, rules="demo", model="fixture", max_tokens=128, games=2,
                               seed=7, out=self.root, prices=None)
        cmd = dict(actions=[1], duration=1)
        seen = []

        def play(current, spec, player):
            seen.append(current.seed)
            self.assertFalse(player.history)
            self.assertEqual(player.decide(dict(t=0, board=board()), ["01"]), cmd)
            return dict(outcome="failure", steps=3, private="private")

        with unittest.mock.patch.object(client.SessionPlayer, "request",
                side_effect=["{}", json.dumps(cmd), json.dumps(cmd)]) as request:
            cli.run_session(args, scenario(), play)
        self.assertEqual(seen, [7, 8])
        messages = request.call_args.args[0]["messages"]
        self.assertIn("Rejected", messages[3]["content"])
        self.assertIn("Game 1 failure", messages[-1]["content"])
        self.assertIn(console.screen(board(), [], "", {}), messages[-1]["content"])
        self.assertNotIn("private", str(messages))
        lines = (self.root / "messages.jsonl").read_text().splitlines()
        self.assertEqual([json.loads(line) for line in lines[:-1]], messages)
        for game in ("1", "2"):
            self.assertTrue((self.root / game / "decisions.jsonl").exists())

    def test_event_interrupt(self):
        env = Mock(n_agents=1, map_x=12, map_y=8, max_distance_x=12, max_distance_y=8, _step_mul=8)
        env.spec.env = scenario()["env"]
        env.reset.return_value = (obs(), None)
        env.get_env_info.return_value = info()
        env.pathing_grid.T = [[0, 1]]
        env.unit_sight_range.return_value = 8
        env.get_avail_actions.return_value = [[0, 1, 1]]
        env.get_obs.side_effect = [obs(), obs(0.5)]
        env.step.side_effect = [(0, False, {}), (0, False, {}), (1, True, dict(battle_won=True))]
        player = Mock()
        player.decide.return_value = dict(actions=[1], duration=12)
        self.assertEqual(runtime.drive(env, player)[0], 3)
        self.assertEqual([x.args[0]["t"] for x in player.decide.call_args_list], [0, 2])

    def test_archive_verification(self):
        path = self.root / "episode.zip"
        spec = scenario()
        m = dict(
            schema="gmzz-episode-v2",
            map_name="demo",
            map_sha256=spec["map"]["sha256"],
            decisions=1,
            step_mul=8,
            first_loop=0,
            last_loop=8,
            observation_count=9,
            episode="demo",
            seed=1,
            outcome="success",
            battle_won=True,
            env_info=info(),
        )
        with ZipFile(path, "w") as z:
            z.writestr("manifest.json", json.dumps(m))
            z.writestr("map/demo.SC2Map", b"demo")
            z.writestr("scenario.json", json.dumps(spec))
            z.writestr(
                "projection/0000.json", json.dumps(dict(width=12, height=8, sight=[8], region=12))
            )
            z.writestr("states/0000.json", json.dumps(dict(available=[[0, 1, 1]], obs=obs())))
            z.writestr("decisions/0000.json", json.dumps(dict(actions=[1])))
            for name in [
                "states/0001.json",
                "game-info.pb",
                "engine.pb",
                "terrain.json",
                "requests/0000.pb",
                "responses/0000.pb",
            ] + [f"observations/{i:07}.pb" for i in range(9)]:
                z.writestr(name, b"fixture")
        log = self.root / "log"
        files.record(log, dict(t=0, board=board(), command=dict(actions=[1], duration=1)))
        self.assertEqual(score(path, spec, log)["checked_observations"], 1)
        files.record(log, dict(t=0, board=board(), command=dict(actions=[2], duration=1)))
        with self.assertRaises(ValueError):
            score(path, spec, log)
