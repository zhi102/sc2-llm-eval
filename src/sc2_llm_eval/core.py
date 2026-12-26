"""A game exposes public observations and a per-slot menu. It owns execution."""

import json


def choose(reply, menus, max_duration=12):
    if type(reply) is not dict or set(reply) != {"actions", "duration"}:
        raise ValueError("Expected actions and duration")
    actions, duration = reply["actions"], reply["duration"]
    if type(duration) is not int or not 1 <= duration <= max_duration:
        raise ValueError(f"duration must be an integer from 1 to {max_duration}")
    if type(actions) is not list or len(actions) != len(menus):
        raise ValueError(f"Expected {len(menus)} actions")
    for i, (action, menu) in enumerate(zip(actions, menus)):
        if type(action) is not int or action not in menu:
            raise ValueError(f"Unit {i}: choose from {list(menu)}")
    return tuple(actions), duration


def episode(game, decide, log, limit):
    """Minimal adapter. observe returns public state and integer-keyed menus.
    step takes a tuple of IDs and returns None while running, else the result.
    """
    for tick in range(limit):
        state, menus = game.observe()
        if not menus or any(not m or any(type(k) is not int for k in m) for m in menus):
            raise ValueError("Expected nonempty integer-keyed menus")
        error = None
        for attempt in range(3):
            reply = decide(state, menus, error)
            try:
                ids, _ = choose(reply, menus, 1)
            except ValueError as exc:
                error = str(exc)
                print(json.dumps(dict(t=tick, rejected=reply, error=error)), file=log)
                continue
            result = game.step(ids)
            print(
                json.dumps(dict(t=tick, state=state, menus=menus, actions=ids, result=result)),
                file=log,
            )
            if result is not None:
                return result
            break
        else:
            raise ValueError(error)
    return "timeout"
