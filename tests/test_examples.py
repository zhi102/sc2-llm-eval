"""Keep the advertised prompts, commands and bridge settings executable offline."""

import json
import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from test_offline import scenario

from sc2_llm_eval import cli, console, protocol, runtime


class Examples(unittest.TestCase):
    def setUp(self):
        repo = Path(__file__).resolve().parents[1]
        self.readme = (repo / "README.md").read_text(encoding="utf8")
        self.snapshots = (repo / "docs/prompt-snapshots.md").read_text(encoding="utf8")
        self.spec = dict(
            env=dict(limit=200, step_mul=8, ability_actions=["depot_lower", "depot_raise"]),
            sizes=dict(n_agents=7),
            public_objective="消灭全部敌方机动单位，至少一名己方陆战队员存活。敌方建筑无需消灭。",
        )

    def test_opening_prompts_match_cli(self):
        self.assertIn("(docs/prompt-snapshots.md)", self.readme)
        english = self.readme.split("## Opening prompts\n")[1].split("\n## ")[0]
        en_goal = (
            "Eliminate all enemy mobile units and keep at least one friendly Marine alive.\n"
            "You do not need to destroy enemy buildings."
        )
        for flags, source, heading, objective in (
            ([], english, "Using the turn tool", en_goal),
            (["--language", "zh"], self.snapshots, "操作 turn 工具", self.spec["public_objective"]),
        ):
            local, recent, session, historical = re.findall(r"```text\n(.*?)\n```", source, re.S)
            self.assertIn("同一会话连续打 5 局" if flags else "Play 5 games", historical)
            rules, _ = local.split("\n\n" + heading)
            for mode, system in [
                (["subagent"], local),
                (["run"], rules + "\n\n" + recent),
                (["run", "--context", "session"], rules + "\n\n" + session),
            ]:
                with self.subTest(mode=mode, flags=flags):
                    args = cli.parser().parse_args(
                        [*mode, *flags, "--print-task", "--spec", "example.sc2te.json"]
                    )
                    spec = dict(self.spec, public_objective=objective)
                    self.assertEqual(cli.task(args, spec), system)

    def test_translations_preserve_command_examples(self):
        section = self.readme.split("## Opening prompts\n")[1].split("\n## ")[0]
        english = re.findall(r"```text\n(.*?)\n```", section, re.S)
        original = re.findall(r"```text\n(.*?)\n```", self.snapshots, re.S)
        for blocks in (english, original):
            self.assertIn("1.0.0 1 U0,U1,U2,U3,U4,U5,U6=stop", blocks[0].splitlines())
        for index in (1, 2):
            reply = json.loads(english[index].splitlines()[-1])
            expected = json.loads(original[index].splitlines()[-1])
            if index == 1:
                note = reply.pop("intra_episode_note")
                self.assertTrue(note.strip() and len(note) <= 100)
                expected.pop("intra_episode_note")
            self.assertEqual(reply, expected)

    def test_documented_orders_agree(self):
        case = self.readme.split("## One decision\n")[1].split("### Valid orders")[0]
        line = re.search(r"```text\n(3\.9\.0 12 .*)\n```", case).group(1)
        api = json.loads(re.search(r"```json\n(.*)\n```", case).group(1))
        tick, *parts = line.split()
        duration, *groups = console.parse_orders(parts)
        self.assertEqual(tick, "3.9.0")
        self.assertEqual(dict(duration=duration, actions=groups), api)
        board = dict(
            available=[[19]] * 4 + [[18]] * 3, actions={"19": "attack_unit_0", "18": "raise"}
        )
        self.assertEqual(protocol.command(api, board)["actions"], [19] * 4 + [18] * 3)

    def test_bridge_receives_scenario_options(self):
        spec = scenario()
        spec["env"].update(force_actions=False, ability_actions=["burrow_down"])
        args = SimpleNamespace(spec=Path("demo.sc2te.json"), out=Path("unused"), seed=1)
        env = Mock()
        fake_modules = {
            "smac.env.sc2_tactics.stratagem.spec": Mock(),
            "sc2_llm_eval.capture": SimpleNamespace(CapturedEnv=env),
        }
        with patch.dict(sys.modules, fake_modules), patch.object(
            runtime, "drive", side_effect=RuntimeError("stop before SC2")
        ), self.assertRaisesRegex(RuntimeError, "stop before SC2"):
            runtime.run(args, spec, Mock())
        self.assertEqual(env.call_args.kwargs["ability_actions"], ["burrow_down"])
        self.assertIs(env.call_args.kwargs["force_actions"], False)
        env.return_value.close.assert_called_once()
