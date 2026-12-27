# sc2-llm-eval

Evaluate a large language model (LLM) on the same StarCraft II tactical scenarios you use for multi-agent reinforcement learning (MARL).

`sc2-llm-eval` connects a model to [StratagemDSL-MARL](https://github.com/rlcourse-2026-sc2/StratagemDSL-MARL). If you already have a compatible `.SC2Map` and `.sc2te.json` pair, you can [try it with an LLM](#quick-start) without rewriting the scenario or training a policy. The environment runs the game and decides who won. This package turns observations into text, checks the model's orders and records the episode for review.

**One model commands every controllable unit. The game pauses while the model thinks.** In the example below, four Marines and three Supply Depots need orders at the same time. The model can focus fire on one Zergling and raise all three Depots in a single reply. Only a valid set of orders advances the game.

[One decision](#one-decision) · [Terrain](#reading-the-map) · [Prompts](#opening-prompts) · [Quick start](#quick-start) · [New scenarios](#create-or-change-a-scenario) · [API or subagent](#choose-a-player) · [Game order and seeds](#schedule-games-and-seeds) · [Results](#audit-a-run)

## How the LLM connects to MARL

```mermaid
flowchart TD
    Files["Scenario files (.SC2Map + .sc2te.json)"] --> Env["StratagemDSL-MARL · StratagemTacticsEnv"]
    Env <--> SC2["StarCraft II"]
    Env <--> RL["PyMARL · QMIX or VDN"]
    Env <--> Eval["sc2-llm-eval"]
    Eval <--> API["Model API"]
    Eval <--> Tool["Subagent using the turn tool"]
```

You can train a QMIX policy with PyMARL and evaluate an LLM on the same map, with the same unit slots, legal actions and victory conditions. The two controllers see different information and issue orders at different intervals. Only the reinforcement learning path needs PyMARL.

| During play | Typical QMIX evaluation in PyMARL | This LLM interface |
| --- | --- | --- |
| Who decides? | Each agent selects its own action. | One model selects an action for every friendly slot. |
| What can the controller see? | Each agent uses its own local observation and history. | The model gets the public objective, static terrain, combined allied vision and a menu for each slot. |
| How are actions chosen? | The policy masks unavailable action IDs. | The model picks names from the menu. The adapter checks them and sends IDs in slot order. |
| How often can the controller change orders? | Typically once per environment step. | The model requests 1–12 steps. Changes in the situation can return control early. |
| What does the environment receive? | One action ID per slot per step. | The same format, including on repeated steps. |

A **slot** is a stable place in the environment's action list. In the seven-slot example, `U0` through `U3` are Marines and `U4` through `U6` are Depots. A slot stays in the list even while its unit is dead or waiting to spawn.

The [game loop](src/sc2_llm_eval/runtime.py) reads local observations and calls `get_avail_actions()` to find each unit's legal moves. The [observation adapter](src/sc2_llm_eval/observation.py) combines what friendly units can see. The adapter keeps the environment's global training state out of the prompt. After validation, `env.step()` advances the simulation. A slow reply still counts against wall-clock timeouts and may incur API charges.

For an LLM vs. MARL comparison, match the map and scenario files, bridge version, seeds, action settings, step length, time limit and victory rules. Report differences in information, coordination and decision frequency alongside win rates. A shared map alone doesn't control for those differences.

## One decision

Here is step 9 of game 3 in *Close the Gate* (`gmzz`), a recorded seven-slot encounter. The screen uses the current format. Some movement options are omitted.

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

`3.9.0` means game 3, step 9, retry 0. A subagent must echo that ID. The API client tracks it for you.

- `[own]` lists every friendly slot you control.
- `[enemy]` lists enemies visible to at least one friendly unit. All four Zerglings are visible, but the Marines can target only the first three. An enemy that disappears may have left sight.
- `[legal]` groups units that have the same menu. Each can still choose a different action.

To focus all four Marines on `E0` and raise all three Depots, the subagent sends one line to `turn`.

```text
3.9.0 12 U0,U1,U2,U3=attack_E0 U4,U5,U6=raise
```

The API player in `session` mode sends the same orders as JSON.

```json
{"actions":["U0,U1,U2,U3=attack_E0","U4,U5,U6=raise"],"duration":12}
```

The two replies translate to `[19,19,19,19,18,18,18]` on this map. The numbers refer to **seven units acting together**. The separate `duration` field asks the environment to repeat that entire set for up to 12 steps, each lasting `env.step_mul` game frames (8 by default).

In this episode the model got control back at step 10. `E0` had dropped to 31.77% health and `U1` could now target only `E0`. The adapter checks after every step for units appearing or disappearing, changes in health, shields, type or inferred Depot state, and orders that have become illegal. Movement alone may leave the orders in effect.

### Valid orders

- List each `U` exactly once. Slot order doesn't matter. You can split a group into `U0=attack_E1` and `U1,U2,U3=attack_E0`. Keep each group free of spaces.
- Copy the action name from the current menu. If two destinations have the same displayed coordinates and action, an `@` suffix identifies the action ID. Copy the suffix too.
- Give `inactive` slots `noop`. Active units can use `noop` only when the menu offers it.
- If any slot is missing, repeated or assigned an illegal action, the adapter rejects the entire reply. Game time stays still while the player corrects it.
- Older scripts can send an integer array in slot order. IDs vary by scenario. Use either integers or named orders in one reply. Episode archives store the numeric actions.

| Menu entry | Effect |
| --- | --- |
| `noop` / `stop` | Issue no new order / actively stop. |
| `north`, `south`, `east`, `west` | Move in the named direction. |
| `move_to(48,29)` / `attack_to(...)` | Move or attack-move to a listed destination. You cannot supply arbitrary coordinates. |
| `attack_E0` | Target enemy unit `E0`. |
| `attack_move_G0` | Attack-move toward the current center of enemy group `G0`. Group and unit IDs are independent. |
| `lower`, `raise`, `heal:U1`, `neural_parasite:E2` | Use an ability with no target, a friendly target or an enemy target. Availability depends on the bridge, scenario and current unit state. |

## Reading the map

The player gets two text views in the same coordinate system. The **terrain** comes from the ground pathing grid at the start of the game. The **unit view** updates at each decision from friendly observations. East increases `x` and north increases `y`.

```text
[terrain] width=80 height=80  y:x
...
20-24:10-38,41-70
25:10-24,27-38,41-70
...
```

Read each line as `y rows : walkable x ranges`. Both endpoints count. Rows 20 through 24 share the same two ranges. At `(25,24)` the ground is walkable. One cell north, `(25,25)` falls in the gap between 24 and 27. The encoder merges identical consecutive rows and omits rows with no walkable cells.

**Why ranges?** You can look up a coordinate without counting characters from the left edge. The ranges preserve the binary grid exactly. To trace a winding corridor or spot a bottleneck, though, the reader has to piece together several rows.

<details>
<summary>How many tokens does the terrain take?</summary>

We counted tokens with tiktoken's `o200k_base` on three maps. Each representation uses newline separators. Counts exclude headers, units and conversation overhead. In the character grid, `#` means blocked and `.` means walkable.

| Map | Grid of `0` and `1` | Grid of `#` and `.` | [Merged ranges](src/sc2_llm_eval/terrain.py) |
| --- | ---: | ---: | ---: |
| Close the Gate (`gmzz`), 80 × 80 | 2,239 | 647 | 705 |
| Lure the Tiger (`dhls`), 88 × 88 | 2,727 | 812 | 827 |
| Besiege Wei to Rescue Zhao (`wwjz`), 80 × 80 | 2,239 | 736 | 945 |

Ranges cost fewer tokens than a digit per cell. The unlabeled character grid was shorter still on all three maps. Adding row and column labels would change its cost. These counts measure text length only. We haven't tested which format helps a model find a route or how either compares with images.

</details>

The static grid omits moving units, changes to gates, live paths and enemy scripts. `inferred=raised` comes from the Depot's menu. It doesn't guarantee the passage is sealed. A listed destination may still be unreachable.

**For experiments with limited vision**, inspect the menus too. The bridge may use unseen units to compute the center targeted by `attack_move_G0`. An action becoming available can itself reveal information. Setting `"force_actions": false` in the scenario's `env` removes group actions. Check other ability and attack masks separately.

## Opening prompts

**English is the default.** Add `--language zh` to `run` or `subagent` for the [Chinese prompts](docs/prompt-snapshots.md). Use `--language en` to override a Chinese schedule. Both modes use the same action names, turn IDs and JSON fields in either language.

The first three examples below are the actual English instructions for *Close the Gate* with seven slots, one game and no extra guidance. Use [`--print-task`](#quick-start) to check the prompt for your own scenario without calling a model.

<details>
<summary>Full subagent task (named-v2)</summary>

```text
You are playing StarCraft II. You alone command all 7 friendly slots.
Eliminate all enemy mobile units and keep at least one friendly Marine alive.
You do not need to destroy enemy buildings.
Each game lasts at most 200 steps of 8 game frames each.
The game pauses while you think or read the map.

Reading the screen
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
Copy move_to and attack_to coordinates from the menu. attack_E0 targets enemy E0.
G marks an enemy group. attack_move_G0 orders an attack-move to its center.
The center may be out of sight. G0 and E0 use independent IDs.
lower lets ground units through a Supply Depot. raise blocks ground units on both sides.
Infer the Depot state from the menu. The path may take time to change.
Choose an integer duration from 1 to 12. The full set of orders repeats each step.
A change in the situation can return control early.
Rejected means game time has not advanced. Correct and resubmit the entire set.

Using the turn tool
Pass one string argument named line. Send an empty string to read the screen.
Once you have a turn ID, send map to read the terrain.
To give orders, separate the current turn ID, duration and order groups with spaces.
The ID is game.step.retry.
Example if the ID is 1.0.0 and every slot can stop
1.0.0 1 U0,U1,U2,U3,U4,U5,U6=stop
Submit one turn at a time. After a rejection, use the ID on the latest screen.
On waiting or Submitted, read again. On end or closed, finish.
Use only turn. Do not automate play, inspect other files, use the network or seek outside advice.
```

</details>

<details>
<summary>API system messages for recent history and full sessions</summary>

Both API modes use the same rules through the line beginning with `Rejected`. The following instructions replace the section on using `turn`. If you pass `--prior`, the client inserts your public note between the rules and these instructions.

**Recent history** (`--context recent`, the default for a single game)

```text
Return one JSON object without code fences or explanation.
Each string in actions gives one group of orders.
Each request includes terrain and up to three recent decisions.
Include an intra_episode_note of 1 to 100 characters.
Example if every slot can stop
{"actions":["U0,U1,U2,U3,U4,U5,U6=stop"],"duration":1,"intra_episode_note":"Ordered all units to stop."}
```

**Full conversation** (`--context session`)

```text
Return one JSON object without code fences or explanation.
Each string in actions gives one group of orders.
Terrain appears on the first screen of each game. Return only actions and duration.
Example if every slot can stop
{"actions":["U0,U1,U2,U3,U4,U5,U6=stop"],"duration":1}
```

</details>

<details>
<summary>English translation of the historical five-game prompt (local-v1)</summary>

The recorded step 9 came from a five-game session with numeric orders. To reconstruct those screens, use `console.screen(board, history, summary, base)`. Live games use `console.screen(board)`. Parsers for the old screens or API observation JSON need to handle the current text format.

```text
You are a StarCraft II player. Eliminate all enemy mobile units and keep at least
one friendly Marine alive. You do not need to destroy enemy buildings.
Play 5 games in the same session. Each lasts at most 200 steps of 8 game frames each.
You may use what you learned in earlier games.
Use only the designated turn tool. An empty argument reads the screen.
The map argument shows static terrain without advancing time.
x increases to the right and y increases upward. Each terrain line lists a range
of y values and the walkable x ranges.
own lists friendly units. enemy lists currently visible enemies.
Each entry gives an ID, type, coordinates and health percentage.
Leaving sight does not imply death.
legal lists available actions by unit. Unit IDs appear left of the equals sign
and action IDs on the right. The first screen and updates explain the actions.
noop issues no new order. stop stops a unit. move_to goes to the given coordinates.
attack_unit_N targets an enemy. attack_move_group_N orders an attack-move.
Lowered Supply Depots allow ground units through. Raised Depots block both sides.
After the tool command, give the turn ID, duration (1 to 12) and 7 action IDs
in unit order starting at 0. Use 0 for dead units.
The turn ID is game.step.retry. Submit once per turn.
Changes may return control early. Read the next screen before deciding again.
On waiting or Submitted, read again. On Rejected, time stands still.
Resubmit all orders with the new ID. On end, finish.
Do not batch turns, automate decisions, inspect other files, use the network or seek outside advice.
```

</details>

### Why repeat the action names?

With numeric orders, the player had to remember what `19` meant and count positions to tell which Marine would receive it. With `named-v2`, the player can look up `U1` in the current menu and write `U1=attack_E0`. That convenience costs tokens.

Across 3,103 recorded decisions in 74 games, converting the actions to names and back recovered every original ID. Counting only the board and menu with `o200k_base`, the mean grew from 266 to 364 tokens per decision. This offline check measured conversion accuracy and input cost. Whether names reduce player errors or improve win rates remains open.

[Sclar et al.](https://arxiv.org/abs/2310.11324) found that formatting preferences vary across models. [Liu et al.](https://aclanthology.org/2024.tacl-1.9/) found that information position affects retrieval in long contexts. Neither study tested these SC2 commands.

## Quick start

You can inspect a scenario and preview prompts without StarCraft II, a model or an API key. The offline tools require Python 3.8 or later. Use Python 3.10 or later if you also plan to export scenarios. Run the Bash examples from the repository root after cloning.

```bash
git clone https://github.com/zhi102/sc2-llm-eval.git
cd sc2-llm-eval
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
sc2-eval --help
python -m unittest discover -s tests -v
```

### Use an existing MARL scenario

Place the two exported files together. The repository ships without maps, game binaries, recorded matches or model credentials. If you need a sample, [export Lure the Tiger](#export-a-script) first, then return here.

```text
maps/dhls_18_enter_signal/
├── dhls_18_enter_signal.SC2Map        Terrain and game triggers
└── dhls_18_enter_signal.sc2te.json    Units, regions, actions and victory rules
```

Set `SPEC` and `OBJECTIVE` for your scenario. Keep them in the same shell for the live examples.

```bash
SPEC=maps/dhls_18_enter_signal/dhls_18_enter_signal.sc2te.json
OBJECTIVE='Protect your base and either destroy the enemy base or eliminate its defenders.'
sc2-eval check --spec "$SPEC"
sc2-eval subagent --spec "$SPEC" --objective "$OBJECTIVE" --print-task
sc2-eval run --spec "$SPEC" --objective "$OBJECTIVE" --print-task
```

For the sample export, look for `slots=13`, `enemies=11`, `termination=intent`, `limit=329` and `step_mul=8`. The check verifies the map hash and basic configuration. Spawn behavior, abilities, triggers and the end of the game still need a live test.

Both `--print-task` commands work offline and leave no run directory. Add `--games` to preview repeated games, or `--context` and `--prior` for the API settings you intend to use. To start playing, [choose a player](#choose-a-player).

### Choose a prompt language

Use `--language en` (default) or `--language zh` on the command line. For a [schedule](#schedule-games-and-seeds), you can set `language` once at the top of the file. The command line takes precedence. The setting applies to the whole session, including the opening task, each game's briefing, tool instructions and order feedback.

The runner accepts a plain string or an object with `en` and `zh` entries for the spec's `public_objective` and each scheduled level's `objective`. See the [bilingual example](schedule.example.json). With an object, the runner selects only the requested text and reports a missing translation before play. A plain string stays in its original language. This also applies to `--objective`, the `--prior` file and `--briefing`. Supply those in the language you want the model to read.

For example, to preview a Chinese task for a spec with a Chinese `public_objective`, run `sc2-eval subagent --spec "$SPEC" --language zh --print-task`. For a bilingual schedule, use `sc2-eval check --schedule schedule.json --language zh` to inspect every selected objective privately.

## Create or change a scenario

For a compatible export, you don't need to edit Python or register a map name here. A standalone SC2 map still needs a matching scenario definition.

### Export a script

[StratagemDSL-RL](https://github.com/rlcourse-2026-sc2/StratagemDSL-RL) supplies the example script and base map. StratagemDSL-MARL supplies the exporter. Keep both checkouts next to `sc2-llm-eval`. Skip any clone you already have.

Packing a map requires StormLib. On macOS, set `STORMLIB_PATH` to your library before exporting, as described in the [upstream setup notes](https://github.com/rlcourse-2026-sc2/StratagemDSL-RL/blob/main/assets/native/README.md).

```bash
git clone https://github.com/rlcourse-2026-sc2/StratagemDSL-RL.git ../StratagemDSL-RL
git clone https://github.com/rlcourse-2026-sc2/StratagemDSL-MARL.git ../StratagemDSL-MARL
python -m pip install -e ../StratagemDSL-RL
python ../StratagemDSL-MARL/tools/strat2sc2te.py \
  ../StratagemDSL-RL/examples/stratagems/dhls_18_enter_signal.strat \
  --base-map ../StratagemDSL-RL/assets/base_maps/dhls_te.SC2Map -o maps
```

If you already packed a matching map, add `--map /path/to/dhls_18_enter_signal.SC2Map` to skip packing. Place that map beside the generated JSON and [check both files](#use-an-existing-marl-scenario).

### Which file should I edit?

| What you want to change | Where to edit | What to check |
| --- | --- | --- |
| Terrain, spawns, enemy behavior, reinforcements, controllable units or mission objectives | Upstream base map and the `world`, `binding sc2`, `plan` and `intent` sections of the `.strat` script | Export again and replace both files together. Editing just the hash or slot counts can hide a mismatched pair. |
| What the player is told | `--objective` or top-level `public_objective` in the spec | The flag takes precedence. This text doesn't change the win condition. Leave enemy scripts and suggested solutions out of blind tests. |
| Step limit and frames per step | Export with `--limit 200 --step-mul 8` or edit `env.limit` and `env.step_mul` | Both must be positive integers. Changing `step_mul` changes how much game time passes between steps. |
| Victory rule, abilities and group actions | `env.termination`, `env.ability_actions`, `env.force_actions` | The bridge must support the selected abilities. Availability also depends on the unit and its state. |
| Game order and per-game seeds | [`schedule.json`](#schedule-games-and-seeds) | Paths are relative to the schedule file. |
| Model, request limits and output | CLI flags and environment variables | Use a new output directory and keep a copy of the spec you ran. |

For example, merge these fields into the exported *Lure the Tiger* spec to set a public objective, keep the script's victory rule and disable enemy group actions. Preserve other fields, including existing `env` settings. Pass the full file to `--spec`.

```json
{
  "public_objective": "Protect your base and either destroy the enemy base or eliminate its defenders.",
  "env": {
    "limit": 329,
    "step_mul": 8,
    "termination": "intent",
    "force_actions": false
  }
}
```

<details>
<summary>Victory rules, ability support and slot counts</summary>

- `intent` is the default. The bridge evaluates `intent.success` and `intent.failure`. The runner disables plan tracking. Check the exporter's `warnings` if conditions depend on plan phases or tokens.
- `army` uses surviving controlled friendly and enemy slots. Buildings and reinforcements that have yet to spawn can affect the outcome.
- `combat_win` needs an extended bridge. In *Close the Gate*, it checks surviving field units and treats buildings separately. The [public bridge at 8a9801f](https://github.com/rlcourse-2026-sc2/StratagemDSL-MARL/blob/8a9801f815eda776becd7192e3d1b2bd44073684/sc2_tactics/stratagem/env.py) lacks this option. Use the matching bridge when reproducing that experiment. The runner excludes `plan` termination and maps built with `--oracle` or `--gameover`.
- Controllable Depots need their own slots and `"ability_actions": ["depot_lower", "depot_raise"]`. Adding an ability doesn't create a slot. See `ABILITY_PRESETS` in the upstream `sc2_tactics/stratagem/env.py`.
- Sum `count` across `forces` with `side="ally"` and `controlled=true` to get `sizes.n_agents`. Other allies count toward `n_ally_assets` and opponents toward `n_enemies`. Include reserved slots for reinforcements. The player commands only the `n_agents` slots.
- The expected `format` is `stratagemdsl.sc2te-scenario.v1`. Use a valid Python identifier for `stem`, such as `my_level`. Check `<stem>.SC2Map`, `map.file`, `map.sha256` and the dimensions together. The exporter also writes the unit statistics, forces and regions needed for live play.

</details>

## Choose a player

| | API | Subagent |
| --- | --- | --- |
| How does it start? | `sc2-eval run` calls a Chat Completions endpoint. | `sc2-eval subagent` starts the game and waits. A separate host runs the player, or you can play manually. |
| How does it read the game? | Each request includes the current board. Terrain appears every request or once per game. | The player calls `turn` to see the board and `turn` with `map` to read terrain. |
| How does it give orders? | One JSON object with named orders and a duration. | One string with the turn ID, duration and named orders. |
| What does it remember? | The last three decisions and their notes by default for one game, or the full conversation in `session` mode. | The host manages conversation history and can keep one player across games. |

Use the API client for unattended runs with an endpoint you already have. Use a subagent to evaluate a player that calls tools or to try a few turns yourself. A subagent can use a remote model. The game controller and the public exchange directory run locally.

### Set up StarCraft II for live games

Both modes need a host that runs SC2. The original live runs used Linux x86_64, SC2 4.10, Python 3.8, [SMAC](https://github.com/oxwhirl/smac) `d6aab33` and [sc2te_env](https://github.com/yungongWang/sc2te_env) `c422ed9`. You can export maps on another machine and copy the resulting pair to the game host.

Use a dedicated virtual environment. The bridge installer overwrites some SMAC files in the active environment. If you switched environments, run `python -m pip install .` there as well. Make sure `../StratagemDSL-MARL` exists, even if you skipped the export.

```bash
python -m pip install 'git+https://github.com/oxwhirl/smac.git@d6aab33' 'protobuf==3.20.3'
git clone https://github.com/yungongWang/sc2te_env.git ../sc2te_env
git -C ../sc2te_env checkout c422ed9
python ../StratagemDSL-MARL/install.py --sc2te ../sc2te_env
export SC2PATH="$HOME/StarCraftII"
python -c 'from smac.env.sc2_tactics.stratagem import StratagemTacticsEnv'
```

Set `SC2PATH` to the actual installation directory. For native replays, also run `python -m pip install mpyq s2protocol` and pass `--native-replay` when starting the game. Each example below uses a fresh output directory.

### Run an API player

Replace the example URL and model name. The client appends `/chat/completions` and sends non-streaming requests. Use HTTPS without embedded credentials, query strings or fragments. Loopback endpoints may use HTTP. Remote endpoints require `GMZZ_API_KEY`. Calls may cost money.

```bash
export GMZZ_BASE_URL='https://your-provider.example/v1'
export GMZZ_MODEL='your-model'
read -rs -p 'API key: ' GMZZ_API_KEY
export GMZZ_API_KEY
sc2-eval run --spec "$SPEC" --objective "$OBJECTIVE" --out runs/api --max-calls 50
```

| Option | Behavior |
| --- | --- |
| `--model`, `--base-url` | Override `GMZZ_MODEL` and `GMZZ_BASE_URL`. |
| `--context recent` | Single-game default. Each request includes terrain, the current board and up to three recent decisions with orders, actual durations and notes. Include `intra_episode_note` in the reply. |
| `--context session` | Resend the full public conversation, including orders, rejection feedback and previous game results. Each game starts with terrain. Reply with only `actions` and `duration`. The client never truncates the history. |
| `--prior experience.txt` | Include up to 500 characters of public guidance. |
| `--max-calls 50`, `--max-tokens 512`, `--timeout 90` | Defaults to 50 requests per session, 512 output tokens per request and a 90-second timeout. Invalid replies allow up to three attempts per decision. Retries use the same budget and call limit. |
| `--token-field max_completion_tokens` | Use this field if the provider rejects the default `max_tokens`. |
| `--prices 1 2 --budget 0.5` | Example input and output prices per million tokens and a session cost limit in the same currency. With a budget, the client stops if usage is missing. Set a hard spending limit with the provider if needed. |

If you already have `decisions.jsonl` and `terrain.json` from the same scenario, `--probe` sends the first recorded board to the model for a format check. **This makes a real API request.** It runs without SC2, supports one game in `recent` mode and produces no new game result.

```bash
sc2-eval run --spec "$SPEC" --objective "$OBJECTIVE" --probe runs/api --out runs/probe
```

### Run a subagent or play manually

In terminal A, start the controller. Use two new directories, one for private records (`--out`) and another for public interaction (`--box`). Neither may contain the other. An optional `--briefing` adds the same public text to the first screen of each game.

```bash
sc2-eval subagent --spec "$SPEC" --objective "$OBJECTIVE" \
  --out runs/local --box runs/public
```

The controller now waits for a player. In terminal B, use the same working directory and Python environment. Read the task and board. Wait for a turn ID before asking for the map or sending orders.

```bash
sc2-eval turn --box runs/public task
sc2-eval turn --box runs/public
sc2-eval turn --box runs/public map
```

In *Lure the Tiger*, if the ID is `1.0.0` and all 13 slots can stop, try stopping for one step.

```bash
sc2-eval turn --box runs/public 1.0.0 1 U0,U1,U2,U3,U4,U5,U6,U7,U8,U9,U10,U11,U12=stop
```

On the separate seven-slot *Close the Gate* map, a first turn could move the Marines and lower the Depots if the menu allows it. Quote orders that contain parentheses in Bash.

```bash
sc2-eval turn --box runs/public 1.0.0 12 'U0,U1,U2,U3=move_to(48,29)' U4,U5,U6=lower
```

On `waiting` or `Submitted`, read again without resending the order. On `Rejected`, check the reason and resubmit every slot with the latest ID. The controller waits up to 1,100 seconds per turn for valid orders. `end` marks a completed session and `closed` an interruption.

<details>
<summary>Connect an isolated Codex subagent</summary>

This example replaces the manual player in terminal B. It requires a Codex App Server with isolated dynamic tools. The experiment used `codex-cli 0.179.0`. Start terminal A, wait for the first observation, set the `PLAYER_MODEL` environment variable in terminal B and run this Python code. The host may incur model charges.

```python
import os
from pathlib import Path
from sc2_llm_eval.isolation import Host, Journal, run_turn

box = Path("runs/public")
with Host() as host, Journal(Path("runs/local/messages.jsonl")) as log:
    host.start(os.environ["PLAYER_MODEL"], box=box)
    log("configuration", host.params)
    run_turn(host, box, (box / "task").read_text(encoding="utf8"), log)
```

Passing `box=box` lets the host read the controller's language before it configures the `turn` tool. Start a new host if you change languages. The [host adapter](src/sc2_llm_eval/isolation.py) checks tool isolation, the selected model, instruction sources and reasoning effort. The player gets only `turn`. The controller checks session and turn IDs and logs the task, tool calls, results and visible replies. Each journal entry includes the previous entry's digest.

Separate directories alone don't isolate processes. For a controlled evaluation, restrict private maps, logs and replays to the controller and verify that the host enforces tool permissions. Use a new `Host` for independent trials. A schedule uses one public directory. Separate launches need fresh directories, even when reusing a `Host` to keep the conversation.

</details>

## Schedule games and seeds

To get started, copy [schedule.example.json](schedule.example.json) with `cp -n schedule.example.json schedule.json`. Git ignores the local copy. The template includes both English and Chinese objectives. This shorter example uses English strings only. Put the scenario definitions in `levels` and edit `games` from top to bottom, one entry per game.

```json
{
  "language": "en",
  "levels": {
    "A": {
      "spec": "maps/dhls_18_enter_signal/dhls_18_enter_signal.sc2te.json",
      "objective": "Protect your base and either destroy the enemy base or eliminate its defenders."
    },
    "B": {
      "spec": "maps/wwjz_18_enter_signal/wwjz_18_enter_signal.sc2te.json",
      "objective": "Protect your besieged base and either destroy the enemy base or eliminate the attackers."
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

This plays *Lure the Tiger* twice, switches to *Besiege Wei to Rescue Zhao*, then returns to the first map with the original seed. Move an entry to change the order. Repeat a level for any number of games.

- `spec` paths resolve relative to the schedule file. You can omit `objective` if the spec supplies `public_objective`.
- `seed` is an integer from 0 to 2,147,483,647 for SC2. Repeating a seed is allowed. It doesn't set model sampling, and changing it may leave scripted spawns unchanged.
- One schedule shares one player session. In the fourth game the player has seen three earlier games, even though the map and seed match game one. For independent first attempts, start separate sessions with fresh histories.

If you followed the [export example](#export-a-script), export the second map too. If you have your own levels, edit the paths and objectives, then run just the check.

```bash
python ../StratagemDSL-MARL/tools/strat2sc2te.py \
  ../StratagemDSL-RL/examples/stratagems/wwjz_18_enter_signal.strat \
  --base-map ../StratagemDSL-RL/assets/base_maps/wwjz_te.SC2Map -o maps
sc2-eval check --schedule schedule.json
```

The offline check lists each scenario, seed, objective, slot count, step limit and map hash in game order. Choose one of the following commands for live play. The subagent still needs a separate player or host.

```bash
sc2-eval run --schedule schedule.json --out runs/api-series
sc2-eval subagent --schedule schedule.json --out runs/local-series --box runs/series-public
```

Each game starts a new environment with its own objective, slots, step length, limit, terrain and menus. The player sees the game count and current situation and can use the public history. The controller keeps aliases, paths, seeds and future objectives private. With a schedule, `--print-task` shows only the shared instructions. Each game's first screen supplies its specific rules.

API schedules use `session` context. All games share `--max-calls` (50 by default) and `--budget`. Allow enough context and calls for the full schedule.

For evenly spaced seeds on one map, add `--games 3 --seed 10 --seed-step 13` to a `--spec` run to get 10, 23 and 36. This shortcut supports 1–5 games. The initial seed and increment both default to 1. With `--schedule`, the list determines the game count. Omit `--spec`, `--games`, `--seed`, `--seed-step`, `--objective` and `--probe`.

## Audit a run

Open the game's `result.json` first. The possible outcomes are `success`, `failure`, `timeout` and `draw`. `steps` counts environment steps. `logged_commands` counts accepted decisions. The request count in `usage.json` can differ from both because orders may repeat and replies can be rejected.

For one game with `--spec`, the game directory is `--out`. For multiple games or any `--schedule` run, look under `1/`, `2/` and so on. The root `config.json` records the resolved schedule.

| What to inspect | Where to look |
| --- | --- |
| Configuration and instructions | Root `config.json`, `task.txt` and `task.json`, including the selected language, prompt version and SHA-256 digest |
| What the model saw and chose | Game directory's `terrain.json`, `decisions.jsonl` and, if needed, `rejected.jsonl` |
| API calls and usage | Each game's `calls.jsonl` and the root `usage.json` |
| Public conversation | Root `messages.jsonl` for API sessions or the journal you selected for the isolated host |
| Original observations and actions at each step | Each game's `episodes/*.zip`. A `.zip.partial` file indicates an incomplete archive. |
| In-game playback | A `.SC2Replay` file if you requested `--native-replay` |

Run an offline audit with the spec for the game you want to inspect. For the single-game API example, use the following command.

```bash
GAME=runs/api
sc2-eval score "$GAME"/episodes/*.zip --spec "$SPEC" --log "$GAME/decisions.jsonl"
```

`score` checks the episode ZIP against the scenario, map hash, frame sequence, legal actions and archived outcome. With `--log` it also checks the actions and durations and uses recorded projection parameters to reconstruct the board from local observations. Older archives may lack those parameters, in which case `checked_observations` is zero.

The auditor reads this package's ZIP format. It cannot score native replays or decide whether the player used a particular tactic. Check map permissions and privacy before sharing an archive. It contains the map, full scenario and raw observations.

## Related work

| Project | What it evaluates |
| --- | --- |
| [TextStarCraft II](https://proceedings.neurips.cc/paper_files/paper/2024/file/f0ebc318e2df08360b2df559e81602e5-Paper-Conference.pdf) | Full matches with text observations, strategic commands and scripted unit control. Chain of Summarization combines information across frames to plan a sequence of actions. |
| [LLM-PySC2](https://papers.nips.cc/paper_files/paper/2025/file/b9523d484af624986c2e0c630ac44ecb-Paper-Conference.pdf) | Macro decisions and unit control through PySC2, including SMAC tasks, custom combat scenarios and teams of agents. |
| [JEV-Star Micro](https://github.com/sc2musa/Jev_Star/blob/main/micro/README.md) | Unit orders on SMAC-Hard maps. Its fixed-step evaluation also pauses for decisions and offers legal actions per unit. Its [terrain encoder](https://github.com/sc2musa/Jev_Star/blob/main/micro/jev_micro/scenario.py) merges identical rows using half-open intervals. |

Use `sc2-llm-eval` when your task already lives in StratagemDSL-MARL or you want to change a scenario's units, triggers and victory rules in a script. For example, you can change when reinforcements arrive, export the new scenario and run both a trained policy and an LLM on it. The LLM adapter needs no map-specific code for changes the bridge already supports.

## Evaluation limits

- **Timing.** The game waits for the player. A win here says little about how the model would cope with continuous real-time play.
- **Information.** The player gets text, including static terrain and a shared view. Audit the [action menu](#reading-the-map) and public objective before claiming that a test hides all enemy information outside vision.
- **Experience.** An improved result on a repeated map could come from remembering positions or orders. To test transfer, compare fresh sessions on a held-out variant with and without the same prior experience. Record the prompt, map hash, seeds and call budget for each condition.
- **Winning tactics.** The environment judges the scenario's outcome. If several tactics can win, a win alone doesn't tell you which one the player used. Inspect the trace before attributing a strategy.

## Troubleshooting

| Symptom | First check |
| --- | --- |
| `External map checksum mismatch` | Was the map replaced after export? Export the map and spec together again. |
| `Declared slots do not match scenario forces` | Recount `side`, `controlled` and `count`, including reinforcements and assets. |
| `Set --objective` | `check --spec` can run without an objective. For previews or play, set `--objective` or `public_objective`. A schedule requires an objective for every level. |
| Missing `smac.env.sc2_tactics.stratagem` | Run the bridge installer in the same Python environment as `sc2-eval`. |
| `Unsupported observation layout` | Check the bridge version and options. The adapter expects movement, enemies, allies, regions and self in that order. |
| `Three invalid replies` | Read `rejected.jsonl` and `task.txt`. Look for code fences, missing slots, an outdated menu or a missing or invalid note. |
| `Call limit reached` | Check session usage and retries before increasing the limit for a new run. |

For implementation details, see the [prompt templates](src/sc2_llm_eval/prompts.py), [observation adapter](src/sc2_llm_eval/observation.py), [screen renderer](src/sc2_llm_eval/console.py), [order parser](src/sc2_llm_eval/protocol.py), [game loop](src/sc2_llm_eval/runtime.py) and [archive checks](src/sc2_llm_eval/audit.py).
