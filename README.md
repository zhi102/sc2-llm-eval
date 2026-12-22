# sc2-llm-eval

把 SC2TE 场景里的可见单位和合法动作翻译给语言模型，校验模型提交的联合动作，并保存可复核的对局记录。支持本地子 Agent 和兼容 Chat Completions 的服务。

场景由使用者提供。仓库不含游戏、课程地图、模型密钥或实验记录。

## 评测框架与接口

一轮决策分三步。游戏环境给出各单位的局部观测和候选动作，框架把己方视野合并成一份文本局面，模型为每个槽位选择动作。框架逐个核对编号，全部合法才把这组指令一起交给游戏。执行结果随下一次观测返回。

| 接入方式 | 模型收到什么 | 模型怎样下令 |
| --- | --- | --- |
| 本地子 Agent | 用 `turn` 读取当前局面和动作菜单，`turn map` 可读地形 | 回合 ID、最长持续步数、按槽位排列的动作编号 |
| 模型 API | 非流式 Chat Completions。系统消息给出目标和操作规则，用户消息包含地形、单位、合法动作及最近三次决策（如有） | 返回 JSON，包含 `actions`、`duration` 和局内备忘 `intra_episode_note` |

**地图和兵种怎么换？** SC2TE 配置和环境决定单位数量、类型及动作表。换成不同种族的混编队伍，模型仍按各自的菜单下令。离线接入检查覆盖五张项目地图，以及「调虎离山」和「围魏救赵」两张外部场景。

| 动作类型 | 例子 | 目标如何指定 |
| --- | --- | --- |
| 基本操作 | 停止、沿四个方向移动、前往指定点 | 环境给出方向或候选坐标 |
| 战斗 | 指定攻击、向编组攻击移动 | 敌军编号或编组编号 |
| 无目标技能 `quick` | 钻地、升降补给站 | 选择技能本身 |
| 友军技能 `ally` | 医疗运输机治疗 | 选择带友军编号的技能 |
| 敌军技能 `enemy` | 感染虫使用神经寄生 | 选择带敌军编号的技能 |

技能需由桥接层支持，并在场景的 `env.ability_actions` 中启用。比如地图上有运输机，并不意味着菜单里就有装卸指令。任意坐标施法需要环境先提供候选落点。

## 模型实际会读到什么？

### 本地子 Agent 的两次决策

以下按第一关 Astra 第 3 局的逐步记录还原。省略了部分单位和重复编号，长行已换行。玩家知道胜负条件和操作规则，提示中没有计策名称、敌军剧本或推荐打法。

**第 0 步**，四名陆战队员和三座补给站分别共用一份动作菜单。

```text
own 0Marine(47.9,22.9)100% ... 4SupplyDepot(54.0,38.0)100%raised ...
enemy 0Zergling(59.0,45.0)100% 1Zergling(60.0,45.0)100%
legal 0123=1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16 456=0,1,17
... 10:move_to(48,29) ... 0:noop 17:lower
```

`0123` 代表 0、1、2、3 号单位。玩家提交 `3.0.0 12 10 10 10 10 17 17 17`，四人向 (48,29) 移动，三座门同时降下。

**第 9 步**，四只跳虫都进入视野。各单位所处的位置不同，能打到的目标也不同。

```text
enemy 0Zergling(50.2,32.9)100% 1Zergling(51.1,33.0)100%
      2Zergling(51.9,33.1)100% 3Zergling(52.9,35.1)100%
legal 023=1,...,16,19,20,21 1=1,...,16,19,20 456=0,1,18
19:attack_unit_0 20:attack_unit_1 21:attack_unit_2 18:raise
```

1 号陆战队员不能选 21，但四个人都能选 19。玩家提交了下面这组指令。

```text
3.9.0 12 19 19 19 19 18 18 18
```

`3.9.0` 表示第 3 局第 9 步首次提交。四人集火 0 号跳虫，三座门同时升起。12 是最长持续步数，这一回合在第 10 步就返回了新局面。动作编号只对当前场景有效。独立版一次启动一局，提交时请沿用屏幕给出的回合 ID。

### API 请求节选

用同一局开局观测离线构造的示例。这里保留系统消息中的关键句，以及用户消息中的一个单位。正式对局使用上面的本地模式。

**system**

```text
在时限内消灭全部敌方机动单位，至少一名陆战队员存活。
Limit 200 steps, 8 game loops per step.
Choose one legal action ID for each of the 7 slots in order.
Inactive slots use 0. Duration 1 to 12 steps, interrupted on public events.
...
Return only JSON with actions, duration and intra_episode_note (1-100 characters).
```

**user** 中的 `own_units["4"]`

```json
{
  "kind": "SupplyDepot",
  "xy": [54.0, 38.0],
  "hp": 1.0,
  "legal": {"0": "noop", "1": "stop", "17": "lower"},
  "state": "raised"
}
```

如果模型为这座门选择 18，校验器会返回 `Unit 4: choose from [0, 1, 17]`。游戏停留在当前步，等待模型重选。

## 离线安装与检查

Python 3.8 及以上。安装后，检查场景、核对归档和运行单元测试只用标准库。

```sh
python -m pip install .
python -m unittest discover -s tests -v
sc2-eval --help
```

将 StratagemDSL-MARL 导出的同名 `demo.sc2te.json` 和 `demo.SC2Map` 放在同一目录。无需注册地图名。

```sh
sc2-eval check --spec maps/demo.sc2te.json
sc2-eval score runs/demo/episodes/EPISODE.zip --spec maps/demo.sc2te.json \
  --log runs/demo/decisions.jsonl
```

- `check` 检查 SC2TE v1 配置、地图 SHA256、兵力和槽位、终局条件及步长。它不启动游戏，也不验证地图触发器。
- `score` 读取本框架的对局 ZIP，检查地图、帧序列、合法动作和归档结果。可选的 `--log` 还会核对指令及持续步数。有投影参数时会从局部观测重建画面，数量见 `checked_observations`。旧归档缺少参数时该数为零。此命令不读取原生回放，也不独立裁定计策胜利。

## 如何接入自己的地图

1. 用课程工具链生成普通 SC2TE 场景，终局条件选 `intent`、`army` 或桥接层支持的 `combat_win`。场景须包含完整的兵力及地图尺寸。先运行 `check`。
2. 准备公开目标，例如“在时限内守住基地”。运行时只向玩家提供目标、地形、局部观测的合并结果与每个槽位的可用动作，避免在目标里写入解法。
3. 运行时按槽位选择动作。每条指令最多持续 12 步，单位出现或消失、血量或护盾变化、门的可用操作改变、动作失效都会提前交回控制权。门状态由菜单推断，不能当作实时通行性。

## 可选的实机运行

另备 Linux x86_64、SC2 4.10、SMAC 与课程的 StratagemDSL-MARL 桥接层。项目使用的环境基于 Python 3.8、SMAC 提交 d6aab33、sc2te_env 提交 c422ed9。用课程的安装脚本把桥接层装进独立环境，再安装本包。原生回放校验另需 mpyq 和 s2protocol。

```sh
python StratagemDSL-MARL/install.py --sc2te /path/to/sc2te_env
python -m pip install . mpyq s2protocol
export SC2PATH=/path/to/StarCraftII
python -c 'from smac.env.sc2_tactics.stratagem import StratagemTacticsEnv'
```

### 本地子 Agent

主控进程启动一局。输出和公开交互目录都需使用新路径。

```sh
sc2-eval subagent --spec maps/demo.sc2te.json --objective '在时限内守住基地' \
  --out runs/local --box runs/public --native-replay
```

玩家端通过另一个终端读取当前局面和地形。提交时依次填当前回合 ID、持续步数和每个槽位的合法动作编号。最后一行是两个单位的示例。

```sh
sc2-eval turn --box runs/public
sc2-eval turn --box runs/public map
sc2-eval turn --box runs/public 1.0.0 3 4 6
```

### 模型 API

通过环境变量设置 GMZZ_API_KEY、GMZZ_BASE_URL 和 GMZZ_MODEL。地址应为可信 HTTPS 服务的接口前缀，客户端会追加 /chat/completions。仅本机允许 HTTP。

```sh
sc2-eval run --spec maps/demo.sc2te.json --objective '在时限内守住基地' \
  --out runs/api --seed 1 --max-calls 50 --native-replay
```

API 模式另要求模型返回 1–100 字符的 `intra_episode_note`，格式错误会反馈给模型，每回合最多三次请求。可用 `--prices 1 2 --budget 0.5` 指定每百万输入和输出 token 单价及估算预算，实际费用由供应商结算。

## 评测边界

- `attack_move_group_N` 由环境计算目标组中心，可能包含视野外成员。严格限制视野的实验应在环境中禁用该动作或限定其目标。
- 本地子 Agent 只应获得公开目录的访问权限。目录分离本身不提供进程隔离。正式对抗评测应由主控独占私有记录和地图，限制玩家的文件访问。
- 归档包含原地图、原始观测与指令，核对时使用可信来源。分享结果前检查地图授权和日志内容。

## 代码入口

[观测转换](src/sc2_llm_eval/observation.py) · [动作校验](src/sc2_llm_eval/core.py) · [交互循环](src/sc2_llm_eval/runtime.py) · [归档复核](src/sc2_llm_eval/audit.py) · [离线用例](tests/test_offline.py)
