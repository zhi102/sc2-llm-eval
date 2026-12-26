# sc2-llm-eval

用一个大语言模型（LLM）指挥一支队伍，在《星际争霸 II》的自定义战术关卡里打完一局，记录它看到了什么、下了哪些指令、最后有没有赢。

本库是 **LLM 和游戏环境之间的评测接口**。它通过 [StratagemDSL-MARL](https://github.com/rlcourse-2026-sc2/StratagemDSL-MARL) 的 `StratagemTacticsEnv` 读取观测、提交动作、取得胜负。你可以把它接到模型 API，也可以让一个子 Agent 用工具玩。两种方式都不需要训练强化学习策略。

- **一个模型控制所有可操作单位。** MARL 环境给每个可控单位分配一个固定位置，称为「槽位」。例如四名陆战队员加三座可升降的补给站，模型一次给七个槽位下令。
- **模型思考时，对局暂停。** 框架等到整组指令合法后才调用 `env.step()`。模型多想十秒，游戏里的敌军也不会多走一步。网络超时、模型费用和实际等待时间仍然存在。
- **关卡决定胜负。** 你提供地图和配套配置。模型从环境获得公开目标、静态地形、己方合并视野和当前可选动作。环境负责执行和判定，框架保存逐步记录供复核。

[看一轮实战](#一轮决策) · [读地图](#地图怎么读) · [看完整提示](#模型的开场提示) · [接入自己的关卡](#接入新关卡) · [接模型](#启动对局) · [安排连打顺序和种子](#连打多局和多关卡) · [复核结果](#复核结果)

## 选哪种接入方式

| | API 玩家 | 子 Agent 玩家 |
| --- | --- | --- |
| 谁调用模型 | `sc2-eval run` 直接请求兼容 Chat Completions 的服务 | `sc2-eval subagent` 启动游戏并等待指令。你另起一个宿主驱动子 Agent，也可手动调试 |
| 模型怎样读局面 | 每次请求带当前局面。地形在每次请求或每局首屏提供 | 调用 `turn` 读局面，传 `map` 读地形 |
| 模型怎样下令 | 返回 JSON，写明单位、动作、持续步数 | 通过 `turn` 提交当前回合标识、持续步数和指令 |
| 能记住什么 | 单局默认带最近三次决策和备忘，可改为完整会话 | 由宿主管理对话历史，同一会话可以连打多局 |
| 适合什么情况 | 已有模型地址和密钥，想自动跑评测 | 想评测会调用工具的 Agent，或先亲手操作几步 |

子 Agent 指的是**一名会使用工具的玩家**。它可以由远程模型驱动。「本地」指主控和交互目录所在的位置。

## 一轮决策

以一局「关门捉贼」的第 9 步为例。下面用当前格式重新显示当时的观测。为方便阅读，省略部分移动选项。

```text
3.9.0 [own]
U0 Marine (48.389,28.493) hp=100%
U1 Marine (47.716,28.644) hp=100%
U2 Marine (47.555,29.319) hp=100%
U3 Marine (48.227,29.162) hp=100%
U4 SupplyDepot (54,38) hp=100% inferred=lowered
U5 SupplyDepot (56,37) hp=100% inferred=lowered
U6 SupplyDepot (53,40) hp=100% inferred=lowered
[enemy]
E0 Zergling (50.471,32.705) hp=100%
E1 Zergling (51.323,32.803) hp=100%
E2 Zergling (51.802,33.298) hp=100%
E3 Zergling (52.872,35.135) hp=100%
[legal]
U0,U1,U2,U3 | stop ... move_to(48,29) ... attack_E0 attack_E1 attack_E2
U4,U5,U6 | noop stop raise
```

`3.9.0` 表示第 3 局、第 9 步、第 0 次重试。子 Agent 需要原样带回这个标识。API 模式由客户端管理回合。

`[own]` 列出己方可控槽位，`[enemy]` 列出至少一个己方单位看见的敌人。**看见不等于能攻击。** 这里能看见四只跳虫，陆战队员的菜单中只有前三只。敌人离开视野后会从列表消失，不能据此判定它已经阵亡。

`[legal]` 每行左侧的单位共用右侧的菜单。它们可以执行不同动作。要让四名陆战队员集火 `E0`，同时升起三座补给站，子 Agent 可以提交一行。

```text
3.9.0 12 U0,U1,U2,U3=attack_E0 U4,U5,U6=raise
```

API 的完整会话模式用同样的动作名。

```json
{"actions":["U0,U1,U2,U3=attack_E0","U4,U5,U6=raise"],"duration":12}
```

这里的 `12` 是**最多重复 12 个环境步**。每步推进 `env.step_mul` 个游戏帧，默认 8 帧。每步结束都检查一次。单位出现或消失、生命或护盾变化、单位类型或补给站推断状态变化、旧动作失效，都会提前交回控制权。单纯移动不一定打断指令。示例里第 10 步就有了新局面，`E0` 的血量降到了 31.77%，`U1` 的指定攻击只剩 `attack_E0`。

### 哪些指令会被接受

- 每个 `U` 恰好写一次，顺序任意。同一动作可合并，也可拆成 `U0=attack_E1` 和 `U1,U2,U3=attack_E0`。组内不要加空格。
- 动作名从本轮菜单原样复制。漏写、重复、目标错误或任一单位不能执行，整组退回，时间不变。若两个同类候选点坐标相同，动作名会带 `@编号` 区分。
- `inactive` 表示槽位当前不在场，可能已阵亡，也可能尚未出场。仍需为它写 `noop`。在场单位只有菜单里有 `noop` 才能选。
- 新格式 `named-v2` 每轮列出完整动作名。旧脚本仍可提交按槽位排列的整数数组。上例在这张图中对应 `[19,19,19,19,18,18,18]`。编号随场景变化，不能混用两种格式。归档始终使用环境的数字编号。

| 菜单上的动作 | 含义 |
| --- | --- |
| `noop` / `stop` | 不下新指令 / 主动停止 |
| `north`、`south`、`east`、`west` | 沿一个方向移动 |
| `move_to(48,29)` / `attack_to(...)` | 移动 / 攻击移动到环境给出的候选点，不能自填任意坐标 |
| `attack_E0` | 指定敌方单位 E0 |
| `attack_move_G0` | 向敌方编组 G0 的当前中心攻击移动。G0 和 E0 的编号彼此独立 |
| `lower`、`raise`、`heal:U1`、`neural_parasite:E2` | 无目标、友方目标或敌方目标技能。实际可用技能取决于桥接层、关卡配置和单位状态 |

## 地图怎么读

模型收到的是两层文字信息。**静态地形**来自开局的地面通行网格，整局不变。**动态局面**来自各单位的局部观测，每次决策更新。两者使用相同的坐标方向，向右为东，x 增大，向上为北，y 增大。

```text
[terrain] width=80 height=80  y:x
...
20-24:10-38,41-70
25:10-24,27-38,41-70
...
```

冒号左边是行号 y，右边是该行可通行的 x 区间，两端都包含。连续多行相同就合并，全不可通行的行省略。例如从 `(25,24)` 向北看一格，`(25,24)` 在第一段里，`(25,25)` 刚好落入下一行的缺口。

**为什么选区间？** 查一个坐标时可以直接找行号和区间，不用从行首数格子。它也能无损还原这张二值网格。代价是看整条走廊、绕路和瓶颈时，需要在脑中拼起相邻的行。

<details>
<summary>文本地图能省多少 token？</summary>

以下是三种真实地形的编码长度。使用 tiktoken 的 `o200k_base`，逐行用换行符连接，不计标题、单位和对话开销。`#` 表示不可通行，`.` 表示可通行。

| 地形 | 逐格 0/1 | 逐格 #/. | [按行合并区间](src/sc2_llm_eval/terrain.py) |
| --- | ---: | ---: | ---: |
| 关门捉贼 80×80 | 2,239 | 647 | 705 |
| 调虎离山 88×88 | 2,727 | 812 | 827 |
| 围魏救赵 80×80 | 2,239 | 736 | 945 |

区间比逐格写数字短。这三张图里，重复的标点还能切成更少的 token。给字符图加行列坐标会改变开销。这里仅比较文字长度，没有测哪一种更容易让模型找到路线。当前接口只发文本，尚未比较直接给图像的效果。

</details>

静态网格没有单位碰撞、动态开关门过程、实时寻路结果或敌军剧本。`inferred=raised` 由补给站菜单推断，不能据此断言通道已封死。即使某个目的地在菜单里，也不保证一定能走到。

**严格限制视野的实验**还要检查动作菜单。环境可能用视野外的成员计算 `attack_move_G0` 的目标，动作是否可选本身也可能提供线索。要去掉这类编组动作，在场景的 `env` 里设 `"force_actions": false`。这只关闭编组动作，其他技能和攻击范围仍由环境决定。

## 模型的开场提示

这是上面七槽位关卡按单局、无额外提示生成的完整子 Agent 任务。多局时会加上局数和经验沿用规则。具体单位、敌人和菜单要等玩家第一次调用 `turn` 才能看到。

<details>
<summary>展开子 Agent 的开场原文</summary>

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

</details>

<details>
<summary>展开 API 的 system 消息末段</summary>

同一关卡共用上面从第一行到 `Rejected` 的全部规则。API 把最后的「操作 turn 工具」一段换成以下内容。指定 `--prior` 时，公开经验插在规则和输出格式之间。

**单局默认的 recent**

```text
只返回一个 JSON 对象，不加代码围栏或解释。actions 数组每个字符串写一组指令。
每次提供地形和最近最多三次决策。另写 1 到 100 个字符的局内备忘 intra_episode_note。
格式示例（假设所有槽位都能停止）
{"actions":["U0,U1,U2,U3,U4,U5,U6=stop"],"duration":1,"intra_episode_note":"已下达停止指令。"}
```

**完整会话 session**

```text
只返回一个 JSON 对象，不加代码围栏或解释。actions 数组每个字符串写一组指令。
地形在每局首屏给出。只返回 actions 和 duration。
格式示例（假设所有槽位都能停止）
{"actions":["U0,U1,U2,U3,U4,U5,U6=stop"],"duration":1}
```

</details>

<details>
<summary>查看历史实验的原始开场提示（local-v1，仅供复核）</summary>

前面第 9 步的记录来自一场连续五局的实验。原始任务如下。旧版用数字下令，复核旧日志时仍可通过四参数 `console.screen(board, history, summary, base)` 重建当时屏幕。新对局使用 `console.screen(board)`。自行解析旧屏幕或旧版 API 观测 JSON 的程序需要适配新版文本格式。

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

</details>

为什么每轮都给动作名？原先要记住开局的动作表，再数清每个数字属于哪个单位。现在模型可以照着最新的 `[legal]` 下令，代价是完整会话会更长。[Sclar 等的提示格式实验](https://arxiv.org/abs/2310.11324)发现不同模型对格式的偏好并不一致，[Liu 等的长上下文实验](https://aclanthology.org/2024.tacl-1.9/)也观察到信息位置会影响检索表现。这两项研究没有在本游戏上比较指令格式。

用 74 局历史记录的 3,103 次决策做离线对照，原动作转换为具名指令再转回数字，全部一致。只统计每步的局面和菜单，按 `o200k_base` 计算，旧版平均 266 个 token，新版 364 个。这个结果能验证动作转换和输入开销，还不能说明模型少犯了多少错误或胜率有何变化。

## 接入新关卡

**普通新关卡不用改这个仓库的 Python 文件，也不用注册地图名。** 有配套的 `.SC2Map` 和 `.sc2te.json` 就能做离线检查。只有剧本时先导出，只有一张普通 SC2 地图时还需要配套的场景定义。

### 1. 安装评测工具

下面的命令从克隆仓库开始，之后都在 `sc2-llm-eval/` 下运行。示例使用 Bash。离线工具要求 Python 3.8+，导出剧本需要 Python 3.10+。如果还要在同一环境跑游戏，可选 Python 3.10。

```bash
git clone https://github.com/zhi102/sc2-llm-eval.git
cd sc2-llm-eval
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
sc2-eval --help
python -m unittest discover -s tests -v
```

如果只想看看模型收到的提示，做到第 4 步即可，不需要装游戏或提供密钥。安装后，单元测试、检查配置、预览提示和复核归档都只用标准库。仓库不包含游戏、关卡包、对局记录或模型密钥。

### 2. 准备一对关卡文件

**已经有导出文件**就把两份文件放在同一目录。下文使用「调虎离山」示例，换关卡时替换 `SPEC` 和 `OBJECTIVE`。

```text
maps/dhls_18_enter_signal/
├── dhls_18_enter_signal.SC2Map        游戏执行的地图，含地形和触发器
└── dhls_18_enter_signal.sc2te.json    环境读取的配置，含单位、区域、动作和胜负条件
```

**从零试跑或手上只有 `.strat` 剧本**，可以用 [StratagemDSL-RL](https://github.com/rlcourse-2026-sc2/StratagemDSL-RL) 自带的剧本和底图走一遍。下面把两个上游仓库放在本仓库旁边，已有的跳过克隆。

```bash
git clone https://github.com/rlcourse-2026-sc2/StratagemDSL-RL.git ../StratagemDSL-RL
git clone https://github.com/rlcourse-2026-sc2/StratagemDSL-MARL.git ../StratagemDSL-MARL
python -m pip install -e ../StratagemDSL-RL
python ../StratagemDSL-MARL/tools/strat2sc2te.py \
  ../StratagemDSL-RL/examples/stratagems/dhls_18_enter_signal.strat \
  --base-map ../StratagemDSL-RL/assets/base_maps/dhls_te.SC2Map -o maps
```

导出不需要运行游戏。打包需要 StormLib，macOS 可按[上游安装说明](https://github.com/rlcourse-2026-sc2/StratagemDSL-RL/blob/main/assets/native/README.md)设置 `STORMLIB_PATH`。已有匹配剧本和打包好的地图时，可在导出命令中加 `--map /path/to/同名.SC2Map` 跳过打包，记得把那张地图也放到生成的 JSON 旁边。

### 3. 确定要改哪一处

| 想改什么 | 改哪里 | 注意事项 |
| --- | --- | --- |
| 地形、出生点、敌军行动、增援、可控单位、任务成败 | 上游底图和 `.strat` 的 `world`、`binding sc2`、`plan`、`intent` 等定义，再重新导出 | 地图和 JSON 一起替换。不要单改哈希或槽位数来通过检查 |
| 展示给模型的目标 | 命令行 `--objective` 或 JSON 顶层 `public_objective` | 命令行优先。改这句话不会改变实际判胜条件。只给目标和公开规则，别把敌军剧本或打法写进去 |
| 步数上限、每步帧数 | 导出时加 `--limit 200 --step-mul 8`，或改 JSON 的 `env.limit`、`env.step_mul` | 都是正整数。改步长会改变每次决策之间的游戏时间 |
| 判胜方式、可用技能、编组动作 | JSON 的 `env.termination`、`env.ability_actions`、`env.force_actions` | 新技能要有桥接层支持。已在场的单位未必能使用对应技能 |
| 模型、随机种子、局数、输出位置 | 运行参数和环境变量 | 每次运行用新的输出目录。为复核保留这次实际使用的 JSON |

例如想为导出的「调虎离山」固定目标、沿用剧本判胜、关闭编组动作，把下面的字段合并进原 JSON。保留其他字段和已有的 `env` 选项。这段是**配置片段**，不能单独作为 `--spec`。

```json
{
  "public_objective": "保护己方基地，摧毁敌方基地或消灭敌方守军。",
  "env": {
    "limit": 329,
    "step_mul": 8,
    "termination": "intent",
    "force_actions": false
  }
}
```

<details>
<summary>怎么选判胜方式、配置技能、检查槽位？</summary>

- `intent` 是默认值。环境求值剧本的 `intent.success` 和 `intent.failure`。本工具关闭了计划跟踪，依赖计划阶段或令牌的条件要先确认能否判定。检查导出器的 `warnings`。
- `army` 按场上存活的己方可控槽位和敌方槽位判定。建筑或尚未出场的增援可能影响结果。
- `combat_win` 只适用于支持它的扩展桥接层。关门捉贼实验按双方野战部队的存亡判胜，建筑单独处理。[课程公开版 8a9801f](https://github.com/rlcourse-2026-sc2/StratagemDSL-MARL/blob/8a9801f815eda776becd7192e3d1b2bd44073684/sc2_tactics/stratagem/env.py)没有这个选项。需要复现实验时请使用配套版本。这里不支持 `plan` 终局、`--oracle` 自动指挥己方或 `--gameover` 地图。
- 例如可控补给站需要对应槽位和 `"ability_actions": ["depot_lower", "depot_raise"]`。给配置加技能不会自动给建筑创建槽位。预置技能和使用限制见上游 `sc2_tactics/stratagem/env.py` 的 `ABILITY_PRESETS`。
- `forces` 中 `side="ally"` 且 `controlled=true` 的单位总数要等于 `sizes.n_agents`。其余友方单位计入 `n_ally_assets`，敌方计入 `n_enemies`。援军也会预留槽位。模型只给 `n_agents` 个槽位下令。
- `format` 应为 `stratagemdsl.sc2te-scenario.v1`。用合法 Python 标识符作 `stem`，例如 `my_level`。地图文件名必须是 `<stem>.SC2Map`，`map.file`、`map.sha256` 和地图尺寸要匹配。导出器还会写入单位属性、兵力构成和区域等实机所需信息。

</details>

### 4. 不启动游戏，先检查配置和提示

```bash
SPEC=maps/dhls_18_enter_signal/dhls_18_enter_signal.sc2te.json
OBJECTIVE='保护己方基地，摧毁敌方基地或消灭敌方守军。'
sc2-eval check --spec "$SPEC"
sc2-eval subagent --spec "$SPEC" --objective "$OBJECTIVE" --print-task
sc2-eval run --spec "$SPEC" --objective "$OBJECTIVE" --print-task
```

示例导出的摘要应包含 `slots=13`、`enemies=11`、`termination=intent`、`limit=329` 和 `step_mul=8`。检查通过说明配对文件和基础字段一致，仍需实机确认出生、技能、触发器和终局。两条 `--print-task` 命令不创建对局目录，不调用模型。可加实际使用的 `--games`、API 的 `--context` 和 `--prior` 预览对应版本。

## 启动对局

### 准备游戏环境

两种玩家都需要能运行 SC2 的主机。项目实机环境使用 Linux x86_64、SC2 4.10、Python 3.8、SMAC `d6aab33` 和 sc2te_env `c422ed9`，剧本可在另一台机器导出。另备 [SMAC](https://github.com/oxwhirl/smac)、[sc2te_env](https://github.com/yungongWang/sc2te_env) 和上面的 StratagemDSL-MARL。安装脚本会覆盖当前环境里的部分 SMAC 文件，请使用独立虚拟环境。

```bash
python -m pip install 'git+https://github.com/oxwhirl/smac.git@d6aab33' 'protobuf==3.20.3'
git clone https://github.com/yungongWang/sc2te_env.git ../sc2te_env
git -C ../sc2te_env checkout c422ed9
python ../StratagemDSL-MARL/install.py --sc2te ../sc2te_env
export SC2PATH="$HOME/StarCraftII"
python -c 'from smac.env.sc2_tactics.stratagem import StratagemTacticsEnv'
```

把 `SC2PATH` 设为实际游戏安装目录。若换了 Python 环境，记得在新环境执行 `python -m pip install .`。需要游戏原生回放时再安装 `python -m pip install mpyq s2protocol`，启动对局时加 `--native-replay`。

### API 玩家

设置 `GMZZ_MODEL` 和 `GMZZ_BASE_URL`，也可用 `--model`、`--base-url`。远程服务还需要环境变量 `GMZZ_API_KEY`。客户端会在地址后加 `/chat/completions`，发送非流式请求。远程地址须使用 HTTPS，不带凭据、查询参数或片段。本机回环地址可用 HTTP。

```bash
export GMZZ_BASE_URL='https://your-provider.example/v1'
export GMZZ_MODEL='your-model'
read -rs -p 'API key: ' GMZZ_API_KEY
export GMZZ_API_KEY
sc2-eval run --spec "$SPEC" --objective "$OBJECTIVE" --out runs/api --max-calls 50
```

替换示例地址和模型名后再运行。调用模型可能产生费用。

| 参数 | 实际行为 |
| --- | --- |
| `--context recent` | 单局默认。每次发送地形、最近最多三次决策的动作、实际持续步数和备忘，以及当前局面。返回值还需 `intra_episode_note` |
| `--context session` | 每次重发完整公开对话，包括已提交的指令、拒绝反馈和上一局结果。每局首屏有地形。只返回 `actions`、`duration`。长会话不会自动截断 |
| `--prior experience.txt` | 附加最多 500 个字符的公开经验 |
| `--max-calls 50`、`--max-tokens 512`、`--timeout 90` | 默认整个会话最多 50 次请求，每次最多输出 512 个 token，请求超时 90 秒。格式或动作错误每轮最多请求三次，重试也计费计次 |
| `--token-field max_completion_tokens` | 服务不接受默认的 `max_tokens` 时切换参数名 |
| `--prices 1 2 --budget 0.5` | 按每百万输入、输出 token 的单价估算会话费用。启用预算后，缺失用量会停止运行。实际扣费以供应商为准，硬上限请在供应商侧设置 |

已有同一关卡的单局记录时，可先做一次格式测试。输入目录应有 `decisions.jsonl` 和 `terrain.json`。这会用首个公开局面**真的调用一次 API**，无需 SC2，仅支持单局 `recent`。它不产生一局新的胜负记录。

```bash
sc2-eval run --spec "$SPEC" --objective "$OBJECTIVE" --probe runs/api --out runs/probe
```

### 子 Agent 或手动调试

终端 A 启动游戏。`--out` 用于私有记录，`--box` 用于公开交互。两个路径都要尚不存在，且不能互相包含。`--briefing` 可在每局首屏附加同一段公开说明。主控会等待玩家，单独运行这条命令不会启动模型。

```bash
sc2-eval subagent --spec "$SPEC" --objective "$OBJECTIVE" \
  --out runs/local --box runs/public
```

终端 B 在相同工作目录和 Python 环境中读取任务、局面和地形。等出现回合标识后再查地图和下令。

```bash
sc2-eval turn --box runs/public task
sc2-eval turn --box runs/public
sc2-eval turn --box runs/public map
```

在「调虎离山」开局，若标识是 `1.0.0` 且全部 13 个槽位都能选 `stop`，可以让全队停一步，观察下一屏。

```bash
sc2-eval turn --box runs/public 1.0.0 1 U0,U1,U2,U3,U4,U5,U6,U7,U8,U9,U10,U11,U12=stop
```

换成前文七槽位的「关门捉贼」，首轮可同时移动和降门。终端里用引号包住含括号的动作。

```bash
sc2-eval turn --box runs/public 1.0.0 12 'U0,U1,U2,U3=move_to(48,29)' U4,U5,U6=lower
```

`waiting` 或 `Submitted` 时重新读屏，不要重复提交。`Rejected` 后检查原因和最新标识，重新提交所有槽位。每轮等待合法指令的时限为 1,100 秒。`end` 表示会话完成，`closed` 表示中断。

<details>
<summary>如何接入隔离的 Codex 子 Agent？</summary>

用下面的主控程序代替手动玩家。它需要支持隔离动态工具的 Codex App Server，实验使用 codex-cli 0.179.0。先启动终端 A，等首个局面出现，再在终端 B 设置 `PLAYER_MODEL` 并运行。宿主调用模型可能产生费用。

```python
import os
from pathlib import Path
from sc2_llm_eval.isolation import Host, Journal, run_turn

box = Path("runs/public")
with Host() as host, Journal(Path("runs/local/messages.jsonl")) as log:
    host.start(os.environ["PLAYER_MODEL"])
    log("configuration", host.params)
    run_turn(host, box, (box / "task").read_text(encoding="utf8"), log)
```

[隔离模块](src/sc2_llm_eval/isolation.py)检查工具隔离、模型、指令来源和推理强度。玩家只拿到 `turn` 工具。主控核对会话和回合，记录任务、工具调用、返回值和可见回复。日志中的每条记录都包含上一条的摘要。

目录分开不等于进程隔离。正式评测应让主控独占地图、私有日志和回放，并确认宿主落实了工具权限。独立对照组使用新 Host。一次启动可以用 `--schedule` 连打多关，共用一个交互目录。分次启动时各用新的交互目录，复用 Host 可以保留经验。

</details>

## 连打多局和多关卡

**想指定每局打哪张图、用哪个随机种子，改一份 `schedule.json` 即可。** 首次使用可以把仓库根目录的 [schedule.example.json](schedule.example.json) 复制为 `schedule.json`。本地这份文件已加入 Git 忽略列表。

```json
{
  "levels": {
    "A": {
      "spec": "maps/dhls_18_enter_signal/dhls_18_enter_signal.sc2te.json",
      "objective": "保护己方基地，摧毁敌方基地或消灭敌方守军。"
    },
    "B": {
      "spec": "maps/wwjz_18_enter_signal/wwjz_18_enter_signal.sc2te.json",
      "objective": "保护被围的己方基地，摧毁敌方基地或消灭围攻部队。"
    }
  },
  "games": [
    {"level": "A", "seed": 42},
    {"level": "A", "seed": 87},
    {"level": "B", "seed": 103},
    {"level": "A", "seed": 42}
  ]
}
```

- `levels` 为每关取一个便于排表的名字。相对路径从赛程文件所在目录算起。若场景已有 `public_objective`，这里可以省略 `objective`。
- `games` 从上到下每行一局。示例先打两局 A，再打 B，最后回到 A。要交换顺序就移动对应行，只打同一关就让每行都引用 A。
- `seed` 是这一局创建 SC2 游戏时使用的整数，范围为 0 到 2,147,483,647，可以重复。它不设置模型采样，也不保证地图的出生位置会变化。示例首尾两局的地图和种子相同，第四局的玩家已经有前三局的经验。

先离线核对整份赛程。用上文的「调虎离山」试跑时，还需要导出示例中的 B 关「围魏救赵」。已有自己的关卡时，直接修改 `levels` 并执行最后一行。

```bash
python ../StratagemDSL-MARL/tools/strat2sc2te.py \
  ../StratagemDSL-RL/examples/stratagems/wwjz_18_enter_signal.strat \
  --base-map ../StratagemDSL-RL/assets/base_maps/wwjz_te.SC2Map -o maps
sc2-eval check --schedule schedule.json
```

检查输出按局列出场景、种子、目标、槽位、步数上限和地图哈希。确认后，按玩家类型选择一条命令。子 Agent 仍需上文的玩家端或宿主。

```bash
sc2-eval run --schedule schedule.json --out runs/api-series
sc2-eval subagent --schedule schedule.json --out runs/local-series --box runs/series-public
```

同一份赛程共用一个玩家会话。每局重新启动环境，按当前关卡更新目标、槽位、步长、时限、地形和动作菜单。玩家只知道总局数、之前的公开对话和当前局面。关卡别名、文件路径、种子和后续目标保留在主控端。`--print-task` 只预览公共开场提示，各关的具体规则在该局首屏提供。

API 使用 `session`，整份赛程共享 `--max-calls`（默认 50）和 `--budget`。长赛程要留意上下文和费用。需要相互独立的首次尝试时，分开启动并使用新会话。

**只想在同一关按固定间隔换种子**，可以继续用 `--spec` 加 `--games 3 --seed 10 --seed-step 13`，依次使用 10、23、36。这种简写支持 1 到 5 局，默认种子和增量都是 1。用 `--schedule` 时局数由列表长度决定，不再传 `--spec`、`--games`、`--seed`、`--seed-step`、`--objective` 或 `--probe`。

## 复核结果

完成一局后先看 `result.json`。`outcome` 可以是 `success`、`failure`、`timeout` 或 `draw`。`steps` 是环境步数，`logged_commands` 是通过校验的模型决策次数，API 请求数另见 `usage.json`。三者可能都不同。

| 想看什么 | 到哪里找 |
| --- | --- |
| 用了什么配置和提示 | 输出根目录的 `config.json`、`task.txt`、`task.json`，含提示版本和 SHA-256 |
| 每次看到了什么、选了什么 | 单局目录的 `terrain.json`、`decisions.jsonl`，有拒绝时另有 `rejected.jsonl` |
| 对话和用量 | API 的 `calls.jsonl`、根目录的 `usage.json`。完整会话或上面的隔离宿主另有 `messages.jsonl` |
| 原始观测和逐步动作 | 单局目录的 `episodes/*.zip`。中断可能留下 `.zip.partial`，不能当作完整对局 |
| 在游戏中播放 | 开局时指定 `--native-replay` 才会保存 `.SC2Replay` |

用 `--spec` 打一局时，单局目录就是 `--out`。多局或使用 `--schedule` 时，记录按顺序放在 `1/`、`2/` 等子目录中。赛程明细保存在根目录的 `config.json` 里，复核时选取对应局的 `--spec`。以下示例复核一次已完成的单局 API 对战。

```bash
GAME=runs/api
sc2-eval score "$GAME"/episodes/*.zip --spec "$SPEC" --log "$GAME/decisions.jsonl"
```

`score` 离线检查本框架的 ZIP、场景、地图哈希、帧序列、动作合法性和归档结果。加 `--log` 会核对动作和持续步数，并在有投影参数时从局部观测重建决策画面。老归档缺少这些参数时 `checked_observations` 为 0。此命令不能读取原生回放，也不独立判断是否使用了某种战术。分享 ZIP 前检查地图授权和隐私，里面有原地图、完整场景和原始观测。

## 常见问题

| 现象 | 先检查什么 |
| --- | --- |
| `External map checksum mismatch` | 地图是否来自同一次导出，文件有没有被替换。换图后重新导出配套配置 |
| `Declared slots do not match scenario forces` | 按 `side`、`controlled` 和 `count` 重新核对兵力与槽位。不要遗漏增援或资产 |
| `Set --objective` | `check` 不要求公开目标，预览和对战需要。传 `--objective` 或补顶层 `public_objective` |
| 找不到 `smac.env.sc2_tactics.stratagem` | 确认运行评测和执行 `install.py` 使用同一个 Python 环境 |
| `Unsupported observation layout` | 检查桥接层版本及观测选项，当前投影器要求移动、敌军、友军、区域和自身五部分 |
| `Three invalid replies` | 查看 `rejected.jsonl` 和 `task.txt`。检查有无代码围栏、缺失的槽位、旧菜单动作或错误的备忘字段 |
| `Call limit reached` | 会话已用完请求次数。先查看用量和重试次数，再决定是否给新会话增加预算 |

想改评测接口时，可从[提示模板](src/sc2_llm_eval/prompts.py)、[观测转换](src/sc2_llm_eval/observation.py)、[局面显示](src/sc2_llm_eval/console.py)、[指令解析](src/sc2_llm_eval/protocol.py)、[游戏循环](src/sc2_llm_eval/runtime.py)和[归档复核](src/sc2_llm_eval/audit.py)读起。
