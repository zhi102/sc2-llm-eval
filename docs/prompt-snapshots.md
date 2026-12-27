# Original player prompts

Use `--language zh` to select these Chinese prompts. See the [default English prompts](../README.md#opening-prompts).
The first three examples use the same seven-slot scenario, a single game and no extra guidance.
Use a Chinese objective or supply both translations as in [the example schedule](../schedule.example.json).
[Offline tests](../tests/test_examples.py) compare them with the CLI output.
For a particular run, use its saved `task.txt` and check the first observation for any extra briefing.

## Subagent task (named-v2)

```text
你是星际争霸 II 玩家，独自指挥己方全部 7 个槽位。
目标　消灭全部敌方机动单位，至少一名己方陆战队员存活。敌方建筑无需消灭。
每局最多 200 步，每步 8 游戏帧。思考和读图时游戏暂停。

看局面
U 是己方槽位，E 是当前可见的敌人。U0 和 E0 是不同单位。
坐标 (x,y) 向东 x 增大，向北 y 增大。hp 和 shield 为剩余百分比。敌人消失不等于阵亡。
地形按 y:x 列出静态可通行格。区间含两端，逗号分隔，未列出的格不可通行。动态阻挡另计。

下指令
只从本轮 [legal] 选动作。竖线左边的每个 U 都能用右边的动作，可拆开下令。
每个 U 恰好出现一次，写成 U编号=动作名。多个单位执行同一动作时，用逗号连接编号，组内不加空格。
inactive 表示当前不在场，填 noop。noop 不下新指令，stop 主动停止。
move_to 和 attack_to 只能照抄菜单中的坐标。attack_E0 指定敌人 E0。
G 是敌方编组。attack_move_G0 向编组中心攻击移动，中心可能在视野外。G0 和 E0 编号无关。
lower 降下补给站让地面单位通过，raise 升起阻挡双方。状态由菜单推断，通行变化可能滞后。
持续步数为 1 到 12 的整数。每步重复整组指令，局面变化可提前返回。
Rejected 表示时间未推进，请按反馈重交整组。

操作 turn 工具
只传一个字符串参数 line。先传空字符串读取局面，拿到回合标识后可传 map 读地形。
下令时依次写当前回合标识、持续步数和各组指令，用空格分隔。标识是 局号.步号.重试次数。
格式示例（假设当前标识为 1.0.0 且所有槽位都能停止）
1.0.0 1 U0,U1,U2,U3,U4,U5,U6=stop
每次只提交一轮。被拒后以屏幕上的标识为准。waiting 或 Submitted 时只重新读取，end 或 closed 时结束。
只用 turn，不写程序代打，不查看其他文件、不访问网络、不获取外部提示。
```

## API system messages (named-v2)

Use the subagent text through the line starting with `Rejected`, then a blank line and
one of the following endings. With `--prior`, the API client inserts the public note before the ending.

### Recent history

```text
只返回一个 JSON 对象，不加代码围栏或解释。actions 数组每个字符串写一组指令。
每次提供地形和最近最多三次决策。另写 1 到 100 个字符的局内备忘 intra_episode_note。
格式示例（假设所有槽位都能停止）
{"actions":["U0,U1,U2,U3,U4,U5,U6=stop"],"duration":1,"intra_episode_note":"已下达停止指令。"}
```

### Full session

```text
只返回一个 JSON 对象，不加代码围栏或解释。actions 数组每个字符串写一组指令。
地形在每局首屏给出。只返回 actions 和 duration。
格式示例（假设所有槽位都能停止）
{"actions":["U0,U1,U2,U3,U4,U5,U6=stop"],"duration":1}
```

## Historical task (local-v1)

The [worked example](../README.md#one-decision) comes from this five-game session.
The original player submitted numeric action IDs.

```text
你是星际争霸 II 的一名玩家。目标是消灭全部敌方机动单位，至少一名己方陆战队员存活。敌方建筑无需消灭。
同一会话连续打 5 局。每局最多 200 步，每步 8 游戏帧。可沿用自己的对局经验。
只用指定的 turn 工具。空参数读取局面，参数 map 查看静态地形，不推进时间。
横坐标向右增大，纵坐标向上增大。地形每行按 y 范围和可通行的 x 区间列出。
own 为己方，enemy 为当前可见敌军。单位按编号、类型、坐标、生命百分比显示。离开视野不代表死亡。
legal 按单位列出可选动作。等号左边是单位编号，右边是动作编号。动作含义见首屏和后续更新。
noop 不下新指令，stop 停止，move_to 前往给定坐标，attack_unit_N 指定敌军，attack_move_group_N 为攻击移动。
补给站降下后地面单位可通过，升起时阻挡双方地面单位。
在工具命令后依次加回合标识、持续步数（1 到 12）、按单位编号从 0 开始排列的 7 个动作编号。阵亡填 0。
回合标识为局号.步号.重试次数。每次只提交一次，局面变化可提前交回控制。读到新局面后再决定下一步。
waiting 或 Submitted 时只重新读取。Rejected 时游戏时间不变，按新标识重交整组。end 时结束。
不得批量下令、用程序做决策、查看其他文件、访问网络或获取外部提示。
```
