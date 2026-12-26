"""Public instructions shared by the API and turn tool. Keep scenario internals private."""

from .protocol import compact

VERSION = "named-v2"


def _intro(spec, objective):
    objective = objective or spec.get("public_objective")
    if not isinstance(objective, str) or not objective.strip():
        raise ValueError("Set --objective to the public objective")
    env = spec["env"]
    slots = spec["sizes"]["n_agents"]
    return [
        f"你是星际争霸 II 玩家，独自指挥己方全部 {slots} 个槽位。",
        f"目标　{objective.strip()}",
        f"每局最多 {env['limit']} 步，每步 {env.get('step_mul', 8)} 游戏帧。思考和读图时游戏暂停。",
    ]


def _mechanics(spec):
    env = spec["env"]
    lines = []
    if env.get("force_actions", True):
        lines.append(
            "G 是敌方编组。attack_move_G0 向编组中心攻击移动，中心可能在视野外。G0 和 E0 编号无关。"
        )
    abilities = env.get("ability_actions", [])
    if "depot_lower" in abilities and "depot_raise" in abilities:
        lines.append(
            "lower 降下补给站让地面单位通过，raise 升起阻挡双方。状态由菜单推断，通行变化可能滞后。"
        )
    return lines


def rules(spec, games, objective):
    if spec is None:
        # A schedule has no fixed map. Only announce the current game at its first observation.
        lines = [
            f"你是星际争霸 II 玩家，同一会话连续打 {games} 局，可以沿用经验。",
            "每局首屏给出本局目标、槽位和时限。每局重新读图，单位编号和动作以本局为准。",
        ]
    else:
        lines = _intro(spec, objective)
        if games > 1:
            lines.append(f"同一会话连续打 {games} 局，可以沿用经验。每局按新局面重新下令。")
    lines.extend(
        [
            "",
            "看局面",
            "U 是己方槽位，E 是当前可见的敌人。U0 和 E0 是不同单位。",
            "坐标 (x,y) 向东 x 增大，向北 y 增大。hp 和 shield 为剩余百分比。敌人消失不等于阵亡。",
            "地形按 y:x 列出静态可通行格。区间含两端，逗号分隔，未列出的格不可通行。动态阻挡另计。",
            "",
            "下指令",
            "只从本轮 [legal] 选动作。竖线左边的每个 U 都能用右边的动作，可拆开下令。",
            "每个 U 恰好出现一次，写成 U编号=动作名。多个单位执行同一动作时，用逗号连接编号，组内不加空格。",
            "inactive 表示当前不在场，填 noop。noop 不下新指令，stop 主动停止。",
            "move_to 和 attack_to 只能照抄菜单中的坐标。attack_E0 指定敌人 E0。",
        ]
    )
    if spec is not None:
        lines.extend(_mechanics(spec))
    lines.append("持续步数为 1 到 12 的整数。每步重复整组指令，局面变化可提前返回。")
    lines.append("Rejected 表示时间未推进，请按反馈重交整组。")
    return "\n".join(lines)


def _example(spec):
    return ",".join(f"U{i}" for i in range(spec["sizes"]["n_agents"])) + "=stop"


def briefing(spec, objective, game, local):
    lines = [f"第 {game} 局", *_intro(spec, objective), *_mechanics(spec)]
    example = _example(spec)
    lines.append("格式示例（假设所有槽位都能停止）")
    lines.append(
        f"{game}.0.0 1 {example}" if local else compact(dict(actions=[example], duration=1))
    )
    return "\n".join(lines) + "\n"


def task_text(spec, games, objective):
    example = ""
    if spec is not None:
        example = f"格式示例（假设当前标识为 1.0.0 且所有槽位都能停止）\n1.0.0 1 {_example(spec)}\n"
    return (
        rules(spec, games, objective)
        + f"""

操作 turn 工具
只传一个字符串参数 line。先传空字符串读取局面，拿到回合标识后可传 map 读地形。
下令时依次写当前回合标识、持续步数和各组指令，用空格分隔。标识是 局号.步号.重试次数。
{example}每次只提交一轮。被拒后以屏幕上的标识为准。waiting 或 Submitted 时只重新读取，end 或 closed 时结束。
只用 turn，不写程序代打，不查看其他文件、不访问网络、不获取外部提示。"""
    )


def api_task(spec, games, objective, context, prior=""):
    text = rules(spec, games, objective)
    if prior:
        text += "\n\n公开经验（以当前局面为准）\n" + prior
    text += "\n\n只返回一个 JSON 对象，不加代码围栏或解释。actions 数组每个字符串写一组指令。"
    if context == "recent":
        text += (
            "\n每次提供地形和最近最多三次决策。另写 1 到 100 个字符的局内备忘 intra_episode_note。"
        )
    else:
        text += "\n地形在每局首屏给出。只返回 actions 和 duration。"
    if spec is None:
        return text
    example = dict(actions=[_example(spec)], duration=1)
    if context == "recent":
        example["intra_episode_note"] = "已下达停止指令。"
    return text + "\n格式示例（假设所有槽位都能停止）\n" + compact(example)
