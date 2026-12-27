"""Public instructions shared by the API and turn tool. Keep scenario internals private."""

from .language import DEFAULT, objective_text, text
from .protocol import compact

VERSION = "named-v2"


def _intro(spec, objective, language):
    goal = objective_text(objective or spec.get("public_objective"), language)
    env = spec["env"]
    slots = spec["sizes"]["n_agents"]
    limit, stride = env["limit"], env.get("step_mul", 8)
    if language == "zh":
        return [
            f"你是星际争霸 II 玩家，独自指挥己方全部 {slots} 个槽位。",
            f"目标　{goal}",
            f"每局最多 {limit} 步，每步 {stride} 游戏帧。思考和读图时游戏暂停。",
        ]
    team = f"all {slots} friendly slots" if slots > 1 else "the single friendly slot"
    return [
        f"You are playing StarCraft II. You alone command {team}.",
        goal,
        f"Each game lasts at most {limit} steps of {stride} game frames each.",
        "The game pauses while you think or read the map.",
    ]


def _mechanics(spec, language):
    env = spec["env"]
    lines = []
    if env.get("force_actions", True):
        lines.append(
            text(
                language,
                "G marks an enemy group. attack_move_G0 orders an attack-move to its center.\n"
                "The center may be out of sight. G0 and E0 use independent IDs.",
                "G 是敌方编组。attack_move_G0 向编组中心攻击移动，中心可能在视野外。G0 和 E0 编号无关。",
            )
        )
    abilities = env.get("ability_actions", [])
    if "depot_lower" in abilities and "depot_raise" in abilities:
        lines.append(
            text(
                language,
                "lower lets ground units through a Supply Depot. raise blocks ground units on both sides.\n"
                "Infer the Depot state from the menu. The path may take time to change.",
                "lower 降下补给站让地面单位通过，raise 升起阻挡双方。状态由菜单推断，通行变化可能滞后。",
            )
        )
    return lines


def rules(spec, games, objective, language=DEFAULT):
    if spec is None:
        # Only announce the current map at its first observation.
        count = "1 game" if games == 1 else f"{games} games"
        lines = [
            text(
                language,
                f"You are playing {count} of StarCraft II in one session. You may use prior experience.\n"
                "Each game starts with its objective, slots and time limit. Read the map again.\n"
                "Use only the unit IDs and actions in the current game.",
                f"你是星际争霸 II 玩家，同一会话连续打 {games} 局，可以沿用经验。\n"
                "每局首屏给出本局目标、槽位和时限。每局重新读图，单位编号和动作以本局为准。",
            )
        ]
    else:
        lines = _intro(spec, objective, language)
        if games > 1:
            lines.append(
                text(
                    language,
                    f"Play {games} games in one session. You may use experience from earlier games.\n"
                    "Choose fresh orders for each new game.",
                    f"同一会话连续打 {games} 局，可以沿用经验。每局按新局面重新下令。",
                )
            )
    lines.append("")
    lines.append(
        text(
            language,
            """Reading the screen
U marks a friendly slot. E marks a currently visible enemy. U0 and E0 are different units.
In (x,y), x increases eastward and y increases northward.
hp and shield are percentages remaining. An enemy leaving sight may still be alive.
Terrain uses y:x to list statically walkable cells. Ranges include both endpoints.
Commas separate ranges. Unlisted cells are blocked. Dynamic obstacles can still block a path.

Giving orders
Choose only from the current [legal] menu. Each U left of the bar can use any action
on the right. Units sharing a menu can receive different orders.
Include every U exactly once as U<number>=<action>. Join units sharing an order
with commas. Do not use spaces inside a group.
Use noop for inactive slots. noop issues no new order. stop actively stops a unit.
Copy move_to and attack_to coordinates from the menu. attack_E0 targets enemy E0.""",
            """看局面
U 是己方槽位，E 是当前可见的敌人。U0 和 E0 是不同单位。
坐标 (x,y) 向东 x 增大，向北 y 增大。hp 和 shield 为剩余百分比。敌人消失不等于阵亡。
地形按 y:x 列出静态可通行格。区间含两端，逗号分隔，未列出的格不可通行。动态阻挡另计。

下指令
只从本轮 [legal] 选动作。竖线左边的每个 U 都能用右边的动作，可拆开下令。
每个 U 恰好出现一次，写成 U编号=动作名。多个单位执行同一动作时，用逗号连接编号，组内不加空格。
inactive 表示当前不在场，填 noop。noop 不下新指令，stop 主动停止。
move_to 和 attack_to 只能照抄菜单中的坐标。attack_E0 指定敌人 E0。""",
        )
    )
    if spec is not None:
        lines.extend(_mechanics(spec, language))
    lines.append(
        text(
            language,
            "Choose an integer duration from 1 to 12. The full set of orders repeats each step.\n"
            "A change in the situation can return control early.\n"
            "Rejected means game time has not advanced. Correct and resubmit the entire set.",
            "持续步数为 1 到 12 的整数。每步重复整组指令，局面变化可提前返回。\n"
            "Rejected 表示时间未推进，请按反馈重交整组。",
        )
    )
    return "\n".join(lines)


def _example(spec):
    return ",".join(f"U{i}" for i in range(spec["sizes"]["n_agents"])) + "=stop"


def _example_label(language):
    return text(language, "Example if every slot can stop", "格式示例（假设所有槽位都能停止）")


def briefing(spec, objective, game, local, language=DEFAULT):
    lines = [text(language, f"Game {game}", f"第 {game} 局")]
    lines.extend(_intro(spec, objective, language))
    lines.extend(_mechanics(spec, language))
    example = _example(spec)
    lines.append(_example_label(language))
    lines.append(
        f"{game}.0.0 1 {example}" if local else compact(dict(actions=[example], duration=1))
    )
    return "\n".join(lines) + "\n"


def task_text(spec, games, objective, language=DEFAULT):
    lines = [rules(spec, games, objective, language), ""]
    lines.append(
        text(
            language,
            """Using the turn tool
Pass one string argument named line. Send an empty string to read the screen.
Once you have a turn ID, send map to read the terrain.
To give orders, separate the current turn ID, duration and order groups with spaces.
The ID is game.step.retry.""",
            """操作 turn 工具
只传一个字符串参数 line。先传空字符串读取局面，拿到回合标识后可传 map 读地形。
下令时依次写当前回合标识、持续步数和各组指令，用空格分隔。标识是 局号.步号.重试次数。""",
        )
    )
    if spec is not None:
        lines.append(
            text(
                language,
                "Example if the ID is 1.0.0 and every slot can stop",
                "格式示例（假设当前标识为 1.0.0 且所有槽位都能停止）",
            )
        )
        lines.append(f"1.0.0 1 {_example(spec)}")
    lines.append(
        text(
            language,
            "Submit one turn at a time. After a rejection, use the ID on the latest screen.\n"
            "On waiting or Submitted, read again. On end or closed, finish.\n"
            "Use only turn. Do not automate play, inspect other files, use the network or seek outside advice.",
            "每次只提交一轮。被拒后以屏幕上的标识为准。waiting 或 Submitted 时只重新读取，end 或 closed 时结束。\n"
            "只用 turn，不写程序代打，不查看其他文件、不访问网络、不获取外部提示。",
        )
    )
    return "\n".join(lines)


def api_task(spec, games, objective, context, prior="", language=DEFAULT):
    lines = [rules(spec, games, objective, language), ""]
    if prior:
        lines.extend(
            [
                text(
                    language,
                    "Prior experience (use the current board if it conflicts)",
                    "公开经验（以当前局面为准）",
                ),
                prior,
                "",
            ]
        )
    lines.append(
        text(
            language,
            "Return one JSON object without code fences or explanation.\n"
            "Each string in actions gives one group of orders.",
            "只返回一个 JSON 对象，不加代码围栏或解释。actions 数组每个字符串写一组指令。",
        )
    )
    if context == "recent":
        lines.append(
            text(
                language,
                "Each request includes terrain and up to three recent decisions.\n"
                "Include an intra_episode_note of 1 to 100 characters.",
                "每次提供地形和最近最多三次决策。另写 1 到 100 个字符的局内备忘 intra_episode_note。",
            )
        )
    else:
        lines.append(
            text(
                language,
                "Terrain appears on the first screen of each game. Return only actions and duration.",
                "地形在每局首屏给出。只返回 actions 和 duration。",
            )
        )
    if spec is not None:
        example = dict(actions=[_example(spec)], duration=1)
        if context == "recent":
            example["intra_episode_note"] = text(
                language, "Ordered all units to stop.", "已下达停止指令。"
            )
        lines.extend([_example_label(language), compact(example)])
    return "\n".join(lines)
