import re
from datetime import date, timedelta


def week_bounds(today: date) -> tuple[date, date]:
    monday = today - timedelta(days=today.weekday())
    return monday, monday + timedelta(days=6)


def parse_date(value: str, today: date) -> date:
    try:
        if re.fullmatch(r"[+-]\d+", value):
            return today + timedelta(days=int(value))
        parts = re.split(r"[:.\-/\\|_,]", value)
        if len(parts) == 3:
            if len(parts[-1]) == 4:
                parts.reverse()
            if len(parts[0]) == 4:
                return date(*map(int, parts))
    except (ValueError, OverflowError):
        pass
    raise ValueError("Expected a valid date like 31/12/2026, 2026-12-31 or +4.")
