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
        self.readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf8")
        self.spec = dict(
            env=dict(limit=200, step_mul=8, ability_actions=["depot_lower", "depot_raise"]),
            sizes=dict(n_agents=7),
            public_objective="消灭全部敌方机动单位，至少一名己方陆战队员存活。敌方建筑无需消灭。",
        )

    def test_opening_prompts_match_cli(self):
        local, recent, session, historical = re.findall(
            r"```text\n(.*?)\n```",
            self.readme.split("## 模型的开场提示\n")[1].split("\n## ")[0],
            re.S,
        )
        self.assertIn("同一会话连续打 5 局", historical)
        rules = local.split("\n\n操作 turn 工具")[0]
        for mode, system in [
            (["subagent"], local),
            (["run"], rules + "\n\n" + recent),
            (["run", "--context", "session"], rules + "\n\n" + session),
        ]:
            args = cli.parser().parse_args([*mode, "--print-task", "--spec", "example.sc2te.json"])
            self.assertEqual(cli.task(args, self.spec), system)

    def test_documented_orders_agree(self):
        case = self.readme.split("## 一轮决策\n")[1].split("### 哪些指令")[0]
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
