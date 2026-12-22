# sc2-llm-eval

把 SC2TE 场景里的可见单位和合法动作翻译给语言模型，校验模型提交的联合动作，并保存可复核的对局记录。支持本地子 Agent 和兼容 Chat Completions 的服务。

场景由使用者提供。仓库不含游戏、课程地图、模型密钥或实验记录。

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
3. 桥接层提供单位类型、动作名、槽位、视野比例和区域观测。框架保留动作编号，翻译已知指令，其余动作沿用环境名称。新技能需要环境先支持合法性判断和执行。带连续坐标或任意目标的技能须先转换为离散候选项。

例如两个单位各自可选 `[1, 4]` 与 `[1, 6]`，提交 `{"actions":[4,6],"duration":3}` 表示最多执行三步。每步重新检查合法性。单位出现或消失、血量或护盾变化、门的可用操作改变，都会提前返回决策。门状态根据动作菜单推断，不能当作实时通行性。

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
