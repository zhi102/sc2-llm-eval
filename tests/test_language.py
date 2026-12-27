"""Exercise both player languages without starting SC2 or a model."""

import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch

from test_offline import board, scenario

from sc2_llm_eval import cli, client, console, files, isolation, runtime, schedule

GOALS = {"en": "Protect the base.", "zh": "保护基地。"}
HAN = r"[\u4e00-\u9fff]"


class LanguageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.spec = self.root / "demo.sc2te.json"
        files.record(self.spec, dict(scenario(), public_objective=GOALS))
        (self.root / "demo.SC2Map").write_bytes(b"demo")
        self.path = self.root / "schedule.json"
        self.plan = dict(
            language="zh",
            levels={
                "a": dict(spec=self.spec.name),
                "b": dict(spec=self.spec.name, objective=dict(en="Retreat.", zh="撤退。")),
            },
            games=[dict(level="a", seed=1), dict(level="b", seed=1)],
        )
        files.record(self.path, self.plan)

    def call(self, *args):
        out = StringIO()
        with patch("sys.argv", ["sc2-eval", *map(str, args)]), redirect_stdout(out):
            cli.main()
        return out.getvalue()

    def test_single_game_preview_and_explicit_text(self):
        prior = self.root / "prior"
        prior.write_text("Check the north road.", encoding="utf8")
        for mode in ("run", "subagent"):
            args = (mode, "--spec", self.spec, "--print-task", "--games", "2")
            default = self.call(*args)
            self.assertEqual(default, self.call(*args, "--language", "en"))
            self.assertNotRegex(default, HAN)
            self.assertIn(GOALS["en"], default)
            zh = self.call(*args, "--language", "zh")
            self.assertIn("同一会话连续打 2 局", zh)
            self.assertIn(GOALS["zh"], zh)
            self.assertNotIn(GOALS["en"], zh)
        task = self.call(
            "run", "--spec", self.spec, "--objective", "守城", "--prior", prior, "--print-task"
        )
        self.assertIn("守城", task)
        self.assertIn("Check the north road.", task)
        self.assertNotIn(GOALS["en"], task)

    def test_schedule_language_and_override(self):
        for fields, lang in [((), "zh"), (("--language", "en"), "en")]:
            rows = json.loads(self.call("check", "--schedule", self.path, *fields))
            self.assertEqual([r["language"] for r in rows], [lang, lang])
            self.assertEqual(rows[0]["objective"], GOALS[lang])
            self.assertEqual(rows[1]["objective"], self.plan["levels"]["b"]["objective"][lang])
            for mode in ("run", "subagent"):
                task = self.call(mode, "--schedule", self.path, "--print-task", *fields)
                self.assertIn("2 games" if lang == "en" else "2 局", task)
                for row in rows:
                    self.assertNotIn(row["objective"], task)

    def test_missing_translation_fails_before_play(self):
        self.plan["levels"]["b"]["objective"] = dict(en="Retreat.")
        files.record(self.path, self.plan)
        with patch.object(runtime, "run") as run, redirect_stderr(StringIO()) as err:
            with self.assertRaises(SystemExit):
                self.call("run", "--schedule", self.path, "--out", self.root / "out")
        self.assertIn("Missing objective for language 'zh'", err.getvalue())
        run.assert_not_called()
        self.assertFalse((self.root / "out").exists())
        for bad in ("auto", False, "", None):
            files.record(self.path, dict(self.plan, language=bad))
            with self.assertRaisesRegex(ValueError, "Language"):
                schedule.load(self.path)

    def test_api_messages_and_retries(self):
        def play(args, spec, player):
            return self.play_one(player)

        def trigger_retry(payload):
            requests.append(payload["messages"])
            actions = ["U0=stop"] if len(requests) % 2 == 0 else ["U0=raise"]
            reply = dict(actions=actions, duration=1)
            if recent:
                reply["intra_episode_note"] = "ok"
            return json.dumps(reply)

        for lang in ("en", "zh"):
            for recent in (False, True):
                out = self.root / f"{lang}-{recent}"
                requests = []
                source = ("--spec", self.spec) if recent else ("--schedule", self.path)
                with patch.dict(os.environ, SC2PATH=str(self.root)), patch.object(
                    runtime, "run", play
                ), patch.object(client.Player, "request", side_effect=trigger_retry):
                    self.call(
                        "run",
                        *source,
                        "--out",
                        out,
                        "--language",
                        lang,
                        "--model",
                        "mock",
                        "--base-url",
                        "http://localhost",
                    )
                self.assertEqual(len(requests), 2 if recent else 4)
                self.assertIn(GOALS[lang], str(requests[0]))
                self.assertIn("cannot use" if lang == "en" else "不能执行", str(requests[1]))
                if not recent:
                    goal = self.plan["levels"]["b"]["objective"][lang]
                    self.assertNotIn(goal, str(requests[1]))
                    self.assertIn(goal, requests[2][-1]["content"])
                if lang == "en":
                    self.assertNotRegex(str(requests), HAN)
                else:
                    self.assertNotIn(GOALS["en"], str(requests))
                self.assertEqual(files.read(out / "config.json")["language"], lang)
                self.assertEqual(files.read(out / "task.json")["language"], lang)
                self.assertEqual(
                    (out / "task.txt").read_text(encoding="utf8"), requests[0][0]["content"]
                )

    def play_one(self, player):
        cmd = player.decide(dict(t=0, board=board()), ["01"])
        self.assertEqual(cmd, dict(actions=[1], duration=1))
        return dict(steps=1, outcome="success")

    def test_subagent_briefing_feedback_and_host(self):
        def play(args, spec, player):
            files.record(box / f"reply-{player.game}.0.0", [1, "U0=raise"])
            files.record(box / f"reply-{player.game}.0.1", [1, "U0=stop"])
            return self.play_one(player)

        for lang in ("zh", "en"):
            box = self.root / ("public-" + lang)
            flags = [] if lang == "zh" else ["--language", lang]
            with patch.dict(os.environ, SC2PATH=str(self.root)), patch.object(
                runtime, "run", play
            ), patch.object(console, "show", wraps=console.show) as screens:
                self.call(
                    "subagent",
                    "--schedule",
                    self.path,
                    "--out",
                    self.root / lang,
                    "--box",
                    box,
                    *flags,
                )
            self.assertEqual(console.box_language(box), lang)
            public = "\n".join(call.args[2] for call in screens.call_args_list)
            self.assertIn(GOALS[lang], public)
            self.assertIn(self.plan["levels"]["b"]["objective"][lang], public)
            self.assertIn("cannot use" if lang == "en" else "不能执行", public)
            response = dict(
                isolatedDynamicTools=True,
                model="mock",
                instructionSources=[],
                reasoningEffort="medium",
                thread=dict(id="thread"),
            )
            with patch("sc2_llm_eval.isolation.subprocess.Popen"), patch.object(
                isolation.Host, "call", return_value=response
            ):
                with isolation.Host() as host:
                    host.start("mock", box=box)
                    params = host.params
                    self.assertEqual(host.language, lang)
            for value in (
                public,
                params["baseInstructions"],
                params["developerInstructions"],
                params["dynamicTools"][0]["description"],
            ):
                if lang == "en":
                    self.assertNotRegex(value, HAN)
                else:
                    self.assertRegex(value, HAN)
            mismatched = Mock(language="en" if lang == "zh" else "zh")
            with self.assertRaisesRegex(ValueError, "language differs"):
                isolation.run_turn(mismatched, box, "test", Mock())
            mismatched.call.assert_not_called()
