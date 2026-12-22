import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_offline import board, scenario

from sc2_llm_eval import cli, client, files, runtime


class SessionTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = self.root = Path(work.name)
        self.spec = root / "demo.sc2te.json"
        files.record(self.spec, scenario())
        (root / "demo.SC2Map").write_bytes(b"demo")
        self.common = [
            "--spec",
            str(self.spec),
            "--out",
            str(root / "private"),
            "--objective",
            "test",
        ]
        self.args = cli.parser().parse_args(
            [
                "subagent",
                *self.common,
                "--box",
                str(root / "public"),
                "--games",
                "3",
                "--seed-step",
                "13",
            ]
        )

    def test_multi(self):
        a = self.args
        seen = []

        def fake(current, spec, player):
            seen.append((current.seed, player.game, current.out.name, player.summary))
            return dict(outcome="success", steps=3)

        with patch.dict(os.environ, SC2PATH=str(self.root)), patch.object(runtime, "run", fake):
            cli.live(a, scenario())
        self.assertEqual(
            seen,
            [
                (1, 1, "1", ""),
                (14, 2, "2", "Game 1 success t=3. "),
                (27, 3, "3", "Game 1 success t=3. Game 2 success t=3. "),
            ],
        )
        self.assertEqual((a.out / "task.txt").read_bytes(), (a.box / "task").read_bytes())
        self.assertEqual(files.read(a.box / "screen")["id"], "end")

    def test_seed_limit(self):
        for step in (0, -1, 2**30):
            self.args.seed_step = step
            with self.assertRaises(ValueError):
                cli.live(self.args, scenario())
        self.assertFalse(self.args.out.exists())

    def test_probe(self):
        files.record(
            self.root / "decisions.jsonl", dict(t=0, board=board(), command={"hidden": True})
        )
        files.record(self.root / "terrain.json", ["01"])
        a = cli.parser().parse_args(
            [
                "run",
                *self.common,
                "--probe",
                str(self.root),
                "--model",
                "test",
                "--base-url",
                "http://localhost",
                "--token-field",
                "max_completion_tokens",
            ]
        )
        with patch.object(
            client.Player,
            "request",
            return_value='{"actions":[1],"duration":1,"intra_episode_note":"ok"}',
        ) as request:
            cli.live(a, scenario())
        self.assertEqual(request.call_count, 1)
        self.assertIn("max_completion_tokens", request.call_args.args[0])
        self.assertNotIn("hidden", str(request.call_args))
