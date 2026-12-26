import re


def spans(terrain):
    if (
        not isinstance(terrain, list)
        or not terrain
        or not isinstance(terrain[0], str)
        or not terrain[0]
        or any(
            not isinstance(row, str) or len(row) != len(terrain[0]) or set(row) - {"0", "1"}
            for row in terrain
        )
    ):
        raise ValueError("Expected a rectangular binary pathing grid")

    def span(a, b):
        return str(a) if a == b else f"{a}-{b}"

    lines = []
    y = 0
    while y < len(terrain):
        start = y
        while y + 1 < len(terrain) and terrain[y + 1] == terrain[start]:
            y += 1
        cells = [span(m.start(), m.end() - 1) for m in re.finditer("1+", terrain[y])]
        if cells:
            lines.append(span(start, y) + ":" + ",".join(cells))
        y += 1
    return "\n".join(lines)


def describe(terrain):
    rows = spans(terrain)
    return f"[terrain] width={len(terrain[0])} height={len(terrain)}  y:x\n{rows}"
