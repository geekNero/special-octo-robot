from datetime import date

import pytest

from app.dates import parse_date, week_bounds

TODAY = date(2024, 8, 31)


@pytest.mark.parametrize("separator", list(":.-/\\|_,"))
@pytest.mark.parametrize("fields", [("2020", "12", "31"), ("31", "12", "2020")])
def test_dates(separator, fields):
    assert parse_date(separator.join(fields), TODAY) == date(2020, 12, 31)


@pytest.mark.parametrize(
    "value",
    [
        "",
        "13-13-2020",
        "01-01-01",
        "20240101",
        "+abc",
        "2023-02-29",
        "2/3/4/5",
        "+9999999999",
    ],
)
def test_reject_bad_deadlines(value):
    with pytest.raises(ValueError):
        parse_date(value, TODAY)


@pytest.mark.parametrize(
    "offset,expected",
    [("+1", date(2024, 9, 1)), ("-1", date(2024, 8, 30)), ("+0", TODAY)],
)
def test_relative_dates(offset, expected):
    assert parse_date(offset, TODAY) == expected


def test_week_boundaries():
    assert week_bounds(TODAY) == (date(2024, 8, 26), date(2024, 9, 1))
    assert week_bounds(date(2023, 1, 1)) == (date(2022, 12, 26), date(2023, 1, 1))
