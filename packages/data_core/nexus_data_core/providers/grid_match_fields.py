import re

DURATION = re.compile(
    r"PT(?:(?P<hours>[0-9]+)H)?(?:(?P<minutes>[0-9]+)M)?"
    r"(?:(?P<seconds>[0-9]+)(?:[.,](?P<fraction>[0-9]+))?S)?"
)
PATCH = re.compile(r"[0-9]+\.[0-9]+")


def parse_grid_duration(value: object) -> tuple[int, bool] | None:
    """Return whole elapsed seconds and whether a nonzero fraction was discarded."""
    if not isinstance(value, str) or len(value) > 40:
        return None
    match = DURATION.fullmatch(value)
    if match is None or not any(match.groups()):
        return None
    seconds = int(match["hours"] or 0) * 3600 + int(match["minutes"] or 0) * 60 + int(match["seconds"] or 0)
    if seconds > 2_147_483_647:
        return None
    return seconds, any(digit != "0" for digit in (match["fraction"] or ""))


def grid_version_name(title_version: object) -> str | None:
    label = title_version.get("name") if isinstance(title_version, dict) else None
    return label if isinstance(label, str) and label.strip() else None


def grid_patch_label(label: str | None) -> str | None:
    return label if label is not None and len(label) <= 32 and PATCH.fullmatch(label) else None
