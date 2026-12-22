"""Save the current SC2 game before reset and bind it to the episode result."""

import hashlib
import io
from pathlib import Path


def save_native(env, path, last_loop):
    import mpyq
    from s2protocol import versions

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise FileExistsError(path)
    data = env._controller.save_replay()
    archive = mpyq.MPQArchive(io.BytesIO(data))
    header = versions.latest().decode_replay_header(archive.header["user_data_header"]["content"])
    loops = int(header["m_elapsedGameLoops"])
    if loops < last_loop or not archive.read_file("replay.details"):
        raise ValueError(f"Incomplete replay {path} at {loops}, expected {last_loop}")
    tmp = path.with_suffix(".SC2Replay.tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
    return dict(
        replay=str(path),
        replay_sha256=hashlib.sha256(data).hexdigest(),
        replay_loops=loops,
        replay_build=header["m_version"]["m_baseBuild"],
    )
