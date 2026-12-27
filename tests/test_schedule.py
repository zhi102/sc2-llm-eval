import json
import os
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from test_offline import board, scenario

from sc2_llm_eval import cli, client, files, runtime, schedule


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.path = self.root / "schedule.json"
        self.out = self.root / "runs"
        self.box = self.root / "public"
        self.data = dict(
            levels={
                "private_a": dict(spec="maps/a.sc2te.json", objective="守住基地"),
                "private_b": dict(spec="maps/b.sc2te.json"),
            },
            games=[
                dict(level="private_a", seed=0),
                dict(level="private_a", seed=73),
                dict(level="private_b", seed=2**31 - 1),
                dict(level="private_a", seed=0),
            ],
        )
        files.record(self.path, self.data)
        maps = self.root / "maps"
        maps.mkdir()
        for name in ("a", "b"):
            spec = scenario()
            spec["stem"] = name
            spec["map"].update(file=name + ".SC2Map", sha256=files.digest(name.encode()))
            spec["public_objective"] = "清除守军"
            if name == "b":
                spec["forces"][0]["count"] = spec["sizes"]["n_agents"] = 2
                spec["env"].update(
                    limit=11, step_mul=4, ability_actions=["depot_lower", "depot_raise"]
                )
            files.record(maps / (name + ".sc2te.json"), spec)
            (maps / (name + ".SC2Map")).write_bytes(name.encode())
        self.expected = [("a", 0), ("a", 73), ("b", 2**31 - 1), ("a", 0)]

    def call(self, mode, *flags):
        args = ["sc2-eval", mode, "--schedule", str(self.path), *map(str, flags)]
        out = StringIO()
        with patch.object(sys, "argv", args), redirect_stdout(out):
            cli.main()
        return out.getvalue()

    def test_check_and_preview_are_offline(self):
        with patch.object(runtime, "run") as run, patch.object(client.Player, "request") as req:
            plan = json.loads(self.call("check"))
            self.assertEqual([(r["scenario"], r["seed"]) for r in plan], self.expected)
            for mode in ("run", "subagent"):
                task = self.call(mode, "--print-task")
                self.assertIn("4 games", task)
                for private in ("守住基地", "清除守军", "private_a", "2147483647", ".sc2te.json"):
                    self.assertNotIn(private, task)
            run.assert_not_called()
            req.assert_not_called()
        self.assertEqual(set(self.root.iterdir()), {self.path, self.root / "maps"})

    def test_example_in_readme_matches_template(self):
        repo = Path(__file__).resolve().parents[1]
        template = files.read(repo / "schedule.example.json")
        readme = (repo / "README.md").read_text(encoding="utf8")
        section = readme.split("## Schedule games and seeds\n")[1]
        example = json.loads(re.search(r"```json\n(.*?)\n```", section, re.S).group(1))
        for level in template["levels"].values():
            self.assertEqual(set(level["objective"]), {"en", "zh"})
            level["objective"] = level["objective"]["en"]
        self.assertEqual(template, example)
        self.assertEqual([row["seed"] for row in template["games"]], [42, 87, 103, 42])

    def test_single_and_long_schedules_keep_explicit_seeds_and_numbered_folders(self):
        for length in (1, 6):
            data = dict(self.data, games=[self.data["games"][0]] * length)
            files.record(self.path, data)
            dest = self.root / str(length)
            with patch.dict(os.environ, SC2PATH=str(self.root)), patch.object(
                runtime, "run", return_value=dict(steps=1, outcome="draw")
            ) as run:
                result = self.call(
                    "run", "--out", dest, "--base-url", "http://localhost", "--model", "demo"
                )
            self.assertEqual(len(json.loads(result)), length)
            self.assertEqual(run.call_count, length)
            for i, call in enumerate(run.call_args_list, 1):
                current = call.args[0]
                self.assertEqual(
                    (current.seed, current.context, current.out), (0, "session", dest / str(i))
                )
                self.assertIs(call.args[2], run.call_args_list[0].args[2])

    def test_invalid_schedule(self):
        for bad in (False, -1, 2**31, 1.0, "1", None):
            self.data["games"][-1]["seed"] = bad
            files.record(self.path, self.data)
            with self.subTest(seed=bad), self.assertRaisesRegex(ValueError, "Game 4 seed"):
                schedule.load(self.path)
        for games in ([], [{"level": "C", "seed": 7}], [{"level": "private_a"}]):
            files.record(self.path, dict(self.data, games=games))
            with self.subTest(games=games), self.assertRaises(ValueError):
                schedule.load(self.path)
        self.path.write_text('{"levels":{},"games":[],"games":[]}')
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            schedule.load(self.path)

    def test_no_ambiguous_overrides(self):
        for option in (
            "--spec",
            "--games",
            "--seed",
            "--seed-step",
            "--objective",
            "--probe",
            "--context",
        ):
            value = "recent" if option == "--context" else "1"
            with self.subTest(option=option), redirect_stderr(StringIO()), self.assertRaises(
                SystemExit
            ):
                self.call("run", option, value, "--print-task")

    def test_late_bad_map_stops_before_first_game(self):
        (self.root / "maps/b.SC2Map").write_bytes(b"changed")
        with patch.object(runtime, "run") as run, redirect_stderr(StringIO()) as error:
            with self.assertRaises(SystemExit):
                self.call("subagent", "--out", self.out, "--box", self.box)
            self.assertIn("private_b", error.getvalue())
            run.assert_not_called()
        self.assertFalse(self.out.exists())
        self.assertFalse(self.box.exists())

    def test_subagent_switches_maps_and_reuses_box(self):
        seen = []

        def fake(args, spec, player):
            seen.append((spec["stem"], args.seed))
            self.assertEqual(args.spec.name, spec["stem"] + ".sc2te.json")
            self.assertEqual(player.box, self.box)
            self.assertEqual(player.game, len(seen))
            self.assertEqual(player.folder, self.out / str(player.game))
            self.assertIn(f"{player.game}.0.0 1 ", player.summary)
            self.assertNotIn("private_", player.summary)
            if spec["stem"] == "b":
                self.assertIn("清除守军", player.summary)
                self.assertIn("11 steps of 4 game frames", player.summary)
                self.assertIn("U0,U1=stop", player.summary)
                self.assertIn("lower", player.summary)
            else:
                self.assertIn("守住基地", player.summary)
                self.assertNotIn("清除守军", player.summary)
                self.assertNotIn("lower", player.summary)
            return dict(steps=2, outcome="failure")

        with patch.dict(os.environ, SC2PATH=str(self.root)), patch.object(runtime, "run", fake):
            self.call("subagent", "--out", self.out, "--box", self.box)
        self.assertEqual(seen, self.expected)
        self.assertEqual(
            files.read(self.out / "config.json")["schedule"], json.loads(self.call("check"))
        )
        self.assertEqual(files.read(self.box / "screen")["id"], "end")

    def test_api_preserves_context_but_changes_rules_and_terrain(self):
        seen = []
        requests = []

        def fake(args, spec, player):
            seen.append((spec["stem"], args.seed))
            self.assertEqual(args.context, "session")
            self.assertFalse(player.history)
            b = board()
            if spec["stem"] == "b":
                b["own"]["1"] = b["own"]["0"]
                b["available"].append(b["available"][0])
            cmd = player.decide(dict(t=0, board=b), ["11" if spec["stem"] == "b" else "01"])
            self.assertEqual(cmd["actions"], [1] * spec["sizes"]["n_agents"])
            return dict(steps=1, outcome="success")

        def reply(payload):
            requests.append(payload["messages"])
            group = "U0,U1" if len(requests) == 3 else "U0"
            return json.dumps(dict(actions=[group + "=stop"], duration=1))

        with patch.dict(os.environ, SC2PATH=str(self.root)), patch.object(
            runtime, "run", fake
        ), patch.object(client.SessionPlayer, "request", side_effect=reply):
            self.call(
                "run", "--out", self.out, "--base-url", "http://localhost", "--model", "fixture"
            )
        self.assertEqual(seen, self.expected)
        self.assertEqual([len(messages) for messages in requests], [2, 4, 6, 8])
        self.assertNotIn("清除守军", str(requests[1]))
        self.assertIn("清除守军", requests[2][-1]["content"])
        self.assertIn("0:0-1", requests[2][-1]["content"])
        self.assertIn("守住基地", requests[3][-1]["content"])
        self.assertNotIn("清除守军", requests[3][-1]["content"])
        self.assertNotIn("private_", str(requests))
        self.assertNotIn("2147483647", str(requests))
        self.assertTrue((self.out / "4/decisions.jsonl").exists())

    def test_modified_level_does_not_silently_replace_planned_game(self):
        def change(*args):
            path = self.root / "maps/a.sc2te.json"
            changed = files.read(path)
            changed["env"]["limit"] += 1
            files.record(path, changed)
            return dict(steps=1, outcome="success")

        with patch.dict(os.environ, SC2PATH=str(self.root)), patch.object(
            runtime, "run", side_effect=change
        ) as run, redirect_stderr(StringIO()) as error, self.assertRaises(SystemExit):
            self.call("subagent", "--out", self.out, "--box", self.box)
        self.assertEqual(run.call_count, 1)
        self.assertIn("changed after schedule validation", error.getvalue())
        self.assertEqual(files.read(self.box / "screen")["id"], "closed")
