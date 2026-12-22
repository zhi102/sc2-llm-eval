import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from sc2_llm_eval import console as local_agent
from sc2_llm_eval.isolation import Gate, Host, Journal, run_turn, tool


class Lock(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.b = Path(tmp.name)
        local_agent.show(self.b, "1.0.0", "own public")
        (self.b / "terrain").write_text("map only")
        (self.b / "private").write_text("PRIVATE")
        self.g = Gate(self.b, "player", "match")
        self.n = 0

    def call(self, s="", **kw):
        self.n += 1
        r = dict(
            threadId="player",
            turnId="match",
            tool="turn",
            namespace=None,
            callId=str(self.n),
            arguments={"line": s},
        )
        return self.g.invoke({**r, **kw})

    def test_only_public(self):
        self.assertEqual(self.call(), "1.0.0 own public")
        self.assertEqual(self.call("map"), "map only")
        for s in [
            "task",
            "private",
            "../private",
            "map private",
            "1.0.0 1 2\n1.0.0 2 3",
            "1.0.0 1 2;",
            "1.0.0 1 2 /x",
            "1.0.0 1 2" + " " * 513,
            "2.0.0 1 2",
            None,
        ]:
            with self.assertRaises(ValueError):
                self.call(s)
        with self.assertRaises(ValueError):
            self.call(arguments={"line": "map", "path": "private"})
        self.assertFalse(list(self.b.glob("reply-*")))

    def test_session(self):
        self.call()
        for kv in [
            dict(threadId="other"),
            dict(turnId="stale"),
            dict(tool="read"),
            dict(namespace="other"),
            dict(callId="1"),
        ]:
            with self.assertRaises(PermissionError):
                self.call(**kv)

    def test_once(self):
        self.call()
        with patch.object(local_agent, "turn", return_value="1.1.0 own public") as fn:
            self.call("1.0.0 1 2")
            with self.assertRaises(ValueError):
                self.call("1.0.0 1 2")
            fn.assert_called_once_with(self.b, "1.0.0", [1, 2], wait=25)
        local_agent.show(self.b, "end", "")
        self.call()
        with self.assertRaises(PermissionError):
            self.call()

    def test_task(self):
        spec = dict(env=dict(limit=200), sizes=dict(n_agents=3), stem="private_map")
        text = local_agent.task_text(spec, 1, "守住基地")
        self.assertNotIn("private_map", text)
        self.assertIn("守住基地", text)
        self.assertEqual(set(tool["inputSchema"]["properties"]), {"line"})
        with self.assertRaises(ValueError):
            local_agent.task_text(spec, 1, None)

    def test_host_rejects_missing_isolation(self):
        with patch("sc2_llm_eval.isolation.subprocess.Popen") as popen:
            proc = popen.return_value
            proc.stdout.readline.side_effect = [
                json.dumps(dict(id=1, result={})),
                json.dumps(dict(id=2, result=dict(isolatedDynamicTools=False))),
            ]
            with Host() as host:
                with self.assertRaises(RuntimeError):
                    host.start("fixture")

    def test_broker(self):
        local_agent.show(self.b, "end", "done")
        host = Mock(tid="player")
        host.call.return_value = {"turn": {"id": "match"}}
        host.read.side_effect = [
            dict(
                id=1,
                method="item/tool/call",
                params=dict(
                    threadId="player",
                    turnId="match",
                    tool="turn",
                    callId="1",
                    arguments={"line": ""},
                ),
            ),
            dict(method="turn/completed", params={"turn": {"id": "match", "status": "completed"}}),
        ]
        with Journal(self.b / "log") as log:
            run_turn(host, self.b, "test", log)
        rows = [json.loads(s) for s in (self.b / "log").read_text().splitlines()]
        self.assertEqual([r["kind"] for r in rows], ["task", "call", "result", "completed"])
        self.assertEqual(rows[-1]["previous"], rows[-2]["sha256"])
        self.assertEqual(rows[2]["body"]["contentItems"][0]["text"], "end done")
