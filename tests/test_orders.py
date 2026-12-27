import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from test_offline import scenario

from sc2_llm_eval import cli, client, console, files, prompts, protocol
from sc2_llm_eval.isolation import Gate
from sc2_llm_eval.terrain import describe


def board():
    marine = dict(kind="Marine", xy=[1, 2], hp_fraction=1)
    depot = dict(kind="SupplyDepot", xy=[3, 4], hp_fraction=1)
    return dict(
        own={"0": marine, "1": marine, "2": depot},
        visible_enemies={"0": dict(kind="Roach", xy=[6, 7], hp_fraction=0.5)},
        available=[[1, 4, 19], [1, 4, 19], [0, 1, 18], [0]],
        actions={"0": "noop", "1": "stop", "4": "move_to", "18": "raise", "19": "attack_unit_0"},
        move_targets={"4": [4, 6.5]},
    )


GROUPS = ["U3=noop", "U2=raise", "U1,U0=attack_E0"]
CMD = dict(actions=[19, 19, 18, 0], duration=12)


class Orders(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def test_unambiguous_screen_and_reversible_commands(self):
        view = console.screen(board())
        self.assertIn("U3 inactive", view)
        self.assertNotIn("DEAD", view)
        self.assertIn("E0 Roach (6,7) hp=50%", view)
        self.assertIn("U0,U1 | stop move_to(4,6.5) attack_E0", view)
        self.assertIn("U2 | noop stop raise\nU3 | noop", view)
        for groups in (GROUPS, protocol.orders(board(), CMD["actions"]), CMD["actions"]):
            self.assertEqual(protocol.command(dict(CMD, actions=groups), board()), CMD)

    def test_reject_whole_order(self):
        cases = [
            (GROUPS[:-1], "U0,U1"),
            (GROUPS + ["U1=stop"], "U1"),
            (GROUPS + ["U4=stop"], "U4"),
            (["U0,U0=stop"], "U0"),
            (["U0,U1,U2=attack_E0", "U3=noop"], "U2.*raise"),
            (["U3=stop"], "U3.*noop"),
            (["U0=move_to(4,6)"], "U0.*move_to"),
            (["U0=attack_E1"], "U0.*attack_E0"),
            (["U0=19"], "U0"),
            (["E0=stop"], "U<number>"),
            (["U0=stop", 1], "U<number>"),
            (["U00=stop"], "U00"),
        ]
        for actions, message in cases:
            with self.subTest(actions=actions), self.assertRaisesRegex(ValueError, message):
                protocol.command(dict(actions=actions, duration=1), board())
        for value in (True, 0, 13, "1", 1.5):
            with self.assertRaisesRegex(ValueError, "duration"):
                protocol.command(dict(actions=GROUPS, duration=value), board())

    def test_double_digits_targeted_abilities_and_coincident_waypoints(self):
        b = board()
        b["actions"].update({"2": "heal:ally_10", "3": "move_to", "6": "curse:enemy_0"})
        b["move_targets"]["3"] = b["move_targets"]["4"]
        b["available"] = [[2, 3, 4, 6]] * 11
        ids = [2, 3, 4, 6] + [2] * 7
        names = protocol.orders(b, ids)
        self.assertIn("U10=heal:U10", names[0])
        self.assertIn("U3=curse:E0", names)
        self.assertIn("U1=move_to(4,6.5)@3", names)
        self.assertIn("U2=move_to(4,6.5)@4", names)
        self.assertEqual(console.parse_orders(["2", *names]), [2, *names])
        self.assertEqual(protocol.command(dict(duration=2, actions=names), b)["actions"], ids)

    def test_gate_and_local_retry(self):
        box = self.folder / "public"
        box.mkdir()
        console.show(box, "1.0.0", "current")
        gate = Gate(box, "thread", "turn")

        def call(n, line):
            return gate.invoke(
                dict(
                    threadId="thread",
                    turnId="turn",
                    tool="turn",
                    callId=str(n),
                    arguments=dict(line=line),
                )
            )

        self.assertEqual(call(0, ""), "1.0.0 current")
        for n, bad in enumerate(["U0=../private", "U0=stop\n1.1.0 1 0", "U0=stop;"], 1):
            with self.assertRaises(ValueError):
                call(n, "1.0.0 1 " + bad)
        with patch.object(console, "turn", return_value="1.0.1 retry") as turn:
            call(4, "1.0.0 1 U0=stop")
            turn.assert_called_once_with(box, "1.0.0", [1, "U0=stop"], wait=25)
            with self.assertRaises(ValueError):
                call(5, "1.0.0 1 U0=stop")

        console.turn(box, "1.0.0", [1, "U0=stop"], wait=0)
        files.record(box / "reply-1.0.1", [12, *GROUPS])
        player = console.LocalPlayer(box, self.folder, 1, "")
        obs = dict(t=0, board=board())
        self.assertEqual(player.decide(obs, ["01"]), CMD)
        self.assertEqual(files.read(self.folder / "rejected.jsonl")["id"], "1.0.0")
        self.assertEqual(files.read(self.folder / "decisions.jsonl"), dict(obs, command=CMD))
        self.assertEqual((box / "terrain").read_text(), describe(["01"]))

    def test_recent_names_and_previous_menu(self):
        p = client.Player(
            SimpleNamespace(rules="demo", model="fixture", max_tokens=128), self.folder
        )
        reply = dict(actions=GROUPS, duration=12, intra_episode_note="ok")
        second = board()
        second["available"][0] = [1, 4]
        second["available"][1] = [1, 4]
        del second["actions"]["19"]
        p.request = Mock(
            side_effect=[
                json.dumps(reply),
                json.dumps(reply),
                json.dumps(dict(reply, actions=["U0,U1=stop", "U2,U3=noop"])),
            ]
        )
        self.assertEqual(p.decide(dict(t=0, board=board()), ["01"]), CMD)
        p.decide(dict(t=2, board=second), ["01"])
        user = p.request.call_args.args[0]["messages"][-1]["content"]
        self.assertIn("U0,U1=attack_E0", user.split("[own]")[0])
        self.assertIn('"duration_actual":2', user)
        self.assertNotIn("attack_E0", user.split("[legal]")[1].split("Rejected")[0])
        self.assertIn("Rejected", user)

    def test_session_repeats_all_legal_actions(self):
        p = client.SessionPlayer(
            SimpleNamespace(rules="demo", model="m", max_tokens=64), self.folder
        )
        p.begin(self.folder, 1, "")
        p.request = Mock(return_value=json.dumps(dict(actions=GROUPS, duration=12)))
        for t in (0, 12):
            self.assertEqual(p.decide(dict(t=t, board=board()), ["01"]), CMD)
            self.assertIn(console.screen(board()), p.messages[-2]["content"])
        self.assertNotIn("[terrain]", p.messages[-2]["content"])

    def test_preview_is_offline_for_all_modes(self):
        spec = scenario()
        spec["public_objective"] = "守住基地"
        spec["env"].update(force_actions=False, ability_actions=[dict(name="heal", ability_id=1)])
        path = self.folder / "demo.sc2te.json"
        files.record(path, spec)
        (self.folder / "demo.SC2Map").write_bytes(b"demo")
        for args in (["subagent"], ["run"], ["run", "--games", "2"]):
            output = StringIO()
            with patch(
                "sys.argv", ["sc2-eval", *args, "--spec", str(path), "--print-task"]
            ), patch.object(client.Player, "request") as request, redirect_stdout(output):
                cli.main()
            request.assert_not_called()
            self.assertIn("守住基地", output.getvalue())
            self.assertNotIn("attack_move_G0", output.getvalue())
            self.assertNotIn("demo", output.getvalue())
            self.assertEqual("intra_episode_note" in output.getvalue(), args == ["run"])
        self.assertEqual(len(list(self.folder.iterdir())), 2)
        self.assertIn("other", prompts.task_text(spec, 1, "other"))
