"""Language selection is local to a session. Never translate user text implicitly."""

import json

DEFAULT = "en"
LANGUAGES = ("en", "zh")


def validate(language):
    if language not in LANGUAGES:
        raise ValueError("Language must be 'en' or 'zh'")
    return language


def text(language, en, zh):
    return en if validate(language) == "en" else zh


def objective_text(value, language):
    """Accept an existing plain objective or select one explicitly authored translation."""
    validate(language)
    if isinstance(value, dict):
        if set(value) - set(LANGUAGES):
            raise ValueError("Objective translations must use the keys 'en' and 'zh'")
        if language not in value:
            raise ValueError(f"Missing objective for language '{language}'")
        if any(not isinstance(s, str) or not s.strip() for s in value.values()):
            raise ValueError("Objective translations must be nonempty strings")
        value = value[language]
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Set --objective or supply a public_objective")
    return value.strip()


def rejected(language, reason):
    if isinstance(reason, (json.JSONDecodeError, TypeError)):
        reason = text(language, "Return one valid JSON object.", "请返回一个合法的 JSON 对象。")
    return text(
        language, f"Rejected ({reason}). Time unchanged.", f"Rejected（{reason}）。时间未推进。"
    )
