"""Optional SC2 runtime. Keep the engine and raw recorders out of offline imports."""

import hashlib
import json
from pathlib import Path
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from smac.env.sc2_tactics.stratagem import StratagemTacticsEnv


def json_bytes(value):
    return json.dumps(
        value, default=lambda item: item.tolist(), allow_nan=False, separators=(",", ":")
    ).encode("utf-8")


class EpisodeCapture:
    def __init__(self, archive, env, map_path, mode, seed):
        self.archive = archive
        self.env = env
        self.controller = env._controller
        self.first_loop = self.last_loop = int(env._obs.observation.game_loop)
        self.decision = 0
        self.issued = False
        self.map_path = map_path
        self.mode = mode
        self.seed = seed
        self.write_proto("game-info.pb", self.controller.game_info())
        self.write_proto("engine.pb", self.controller.ping())
        self.write_observation(env._obs)
        self.write_state()
        # Only the advancement of game loops is subdivided. Policy still acts once.
        env._controller = self

    def __getattr__(self, name):
        return getattr(self.controller, name)

    def write_proto(self, name, proto):
        self.archive.writestr(name, proto.SerializeToString())

    def write_observation(self, response):
        loop = response.observation.game_loop
        self.write_proto("observations/%07d.pb" % loop, response)
        self.last_loop = loop

    def next_observation(self, response):
        if response.observation.game_loop != self.last_loop + 1:
            raise RuntimeError("SC2 observation gap after loop %d" % self.last_loop)
        self.write_observation(response)

    def actions(self, request):
        if self.issued:
            raise RuntimeError("Multiple action batches for one decision")
        self.issued = True
        self.write_proto("requests/%04d.pb" % self.decision, request)
        response = self.controller.actions(request)
        if response is not None:
            self.write_proto("responses/%04d.pb" % self.decision, response)
        return response

    def step(self, loops):
        for offset in range(loops):
            result = self.controller.step(1)
            if offset < loops - 1:
                self.next_observation(self.controller.observe())
        return result

    def observe(self):
        response = self.controller.observe()
        self.next_observation(response)
        return response

    def transition(self, start_loop, actions, reward, terminated, info):
        if not self.issued or self.last_loop - start_loop != self.env._step_mul:
            raise RuntimeError("Incomplete action or observation batch")
        self.archive.writestr(
            "decisions/%04d.json" % self.decision,
            json_bytes(
                dict(
                    start_loop=start_loop,
                    end_loop=self.last_loop,
                    actions=actions,
                    reward=reward,
                    terminated=terminated,
                    info=info,
                )
            ),
        )
        self.decision += 1
        self.issued = False
        self.write_state()


class ScenarioCapture(EpisodeCapture):
    def write_state(self):
        env = self.env
        raw = env._obs.observation
        slots = {
            group: [
                (slot.force, str(slot.tag) if slot.filled else None, slot.present)
                for slot in env.tracker.slots(group)
            ]
            for group in env.tracker.groups
        }
        state = dict(
            loop=int(raw.game_loop),
            obs=env.get_obs(),
            state=env.get_state(),
            available=env.get_avail_actions(),
            slots=slots,
            detail=env.last_detail if self.decision else {},
            units=[
                [str(u.tag), u.owner, u.unit_type, u.pos.x, u.pos.y, u.health, u.health_max]
                for u in raw.raw_data.units
                if u.owner in (1, 2) and u.health > 0
            ],
        )
        self.archive.writestr("states/%04d.json" % self.decision, json_bytes(state))

    def complete(self, info):
        env = self.env
        if self.decision * env._step_mul != self.last_loop - self.first_loop:
            raise ValueError("Invalid episode length")
        map_bytes = self.map_path.read_bytes()
        digest = hashlib.sha256(map_bytes).hexdigest()
        if digest != env.spec.raw["map"]["sha256"]:
            raise RuntimeError("Map and scenario specification disagree")
        self.archive.writestr("map/" + self.map_path.name, map_bytes)
        self.archive.writestr("scenario.json", json_bytes(env.spec.raw))
        self.archive.writestr(
            "terrain.json",
            json_bytes(
                ["".join("1" if cell else "0" for cell in row) for row in env.pathing_grid.T]
            ),
        )
        self.archive.writestr(
            "manifest.json",
            json_bytes(
                dict(
                    schema="gmzz-episode-v2",
                    episode=env.capture_id,
                    map_name=env.spec.stem,
                    map_sha256=digest,
                    mode=self.mode,
                    seed=self.seed,
                    step_mul=env._step_mul,
                    first_loop=self.first_loop,
                    last_loop=self.last_loop,
                    decisions=self.decision,
                    observation_count=self.last_loop - self.first_loop + 1,
                    actions=env.get_action_names(),
                    env_info=env.get_env_info(),
                    plan_tracking=env.plan is not None,
                    outcome=env.last_detail["outcome"],
                    battle_won=info["battle_won"],
                )
            ),
        )


class CapturedEnv(StratagemTacticsEnv):
    def __init__(self, *args, capture_dir, **kwargs):
        self.capture_dir = Path(capture_dir)
        self.capture_mode = "blind"
        self.capture_dir.mkdir(exist_ok=True, parents=True)
        self._trace = self._archive = None
        super().__init__(*args, **kwargs)

    def reset(self):
        if self._archive is not None:
            raise RuntimeError("Previous episode has not terminated")
        state = super().reset()
        self.capture_id = self.capture_mode + "-" + uuid4().hex
        self._partial = self.capture_dir / (self.capture_id + ".zip.partial")
        self._archive = ZipFile(self._partial, "x", ZIP_DEFLATED, compresslevel=1)
        self._trace = ScenarioCapture(
            self._archive, self, self.spec.map_path, self.capture_mode, self._seed
        )
        return state

    def step(self, actions):
        trace = self._trace
        start = trace.last_loop
        actions = [int(a) for a in actions]
        reward, done, info = super().step(actions)
        if info.get("restart"):
            raise RuntimeError("SC2 restarted during capture: " + self.capture_id)
        trace.transition(start, actions, reward, done, info)
        if done:
            trace.complete(info)
            self._controller = trace.controller
            self._trace = None
            self._archive.close()
            self._archive = None
            archive = self._partial.with_suffix("")
            self._partial.replace(archive)
        return reward, done, info

    def close(self):
        if self._archive is not None:
            self._archive.close()
            self._archive = None
        if self._trace and self._controller is self._trace:
            self._controller = self._trace.controller
        self._trace = None
        super().close()
