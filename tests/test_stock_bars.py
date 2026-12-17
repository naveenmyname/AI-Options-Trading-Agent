"""Synthetic one-minute stock bars evaluated at fixed instants."""

from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from src.data.stock_bars import BarValidationError, validate_stock_bar


START = datetime(2026, 1, 15, 14, 30, tzinfo=UTC)
END = datetime(2026, 1, 15, 14, 31, tzinfo=UTC)
LIMIT = timedelta(seconds=15)
TICK = timedelta(microseconds=1)


@pytest.fixture
def bar():
    return {
        "symbol": "SPY",
        "start": START,
        "open": 100,
        "high": 101.25,
        "low": Decimal("99.999999999999999999"),
        "close": 100.75,
        "volume": 1200,
    }


def validate(bar, when=END, limit=LIMIT):
    return validate_stock_bar(bar, evaluation_time=when, max_age=limit)


@pytest.mark.parametrize("symbol", ["SPY", "QQQ"])
def test_completed_bar_preserves_values(bar, symbol):
    bar["symbol"] = symbol
    result = validate(bar, END + LIMIT)
    assert result.symbol == symbol
    assert result.start == START
    assert result.open == Decimal("100")
    assert result.high == Decimal("101.25")
    assert result.low == Decimal("99.999999999999999999")
    assert result.close == Decimal("100.75")
    assert result.volume == 1200
    with pytest.raises(FrozenInstanceError):
        result.volume = 0


def test_flat_bar_and_zero_volume(bar):
    bar.update(open=1, high=1, low=1, close=1, volume=0)
    assert validate(bar).volume == 0


@pytest.mark.parametrize("field", ["symbol", "start", "open", "high", "low", "close", "volume"])
def test_missing_fields(bar, field):
    del bar[field]
    with pytest.raises(BarValidationError, match=field):
        validate(bar)


@pytest.mark.parametrize("bad", [None, [], "SPY"])
def test_not_a_bar(bad):
    with pytest.raises(BarValidationError):
        validate(bad)


@pytest.mark.parametrize("bad", ["IWM", "spy", "QQQ ", "", None, []])
def test_unsupported_symbol(bar, bad):
    bar["symbol"] = bad
    with pytest.raises(BarValidationError, match="symbol"):
        validate(bar)


@pytest.mark.parametrize("field", ["open", "high", "low", "close"])
@pytest.mark.parametrize("bad", [
    0, -1, float("inf"), float("-inf"), float("nan"), Decimal("sNaN"),
    Decimal("Infinity"), True, False, "100", None,
])
def test_invalid_price(bar, field, bad):
    bar[field] = bad
    with pytest.raises(BarValidationError, match=field):
        validate(bar)


@pytest.mark.parametrize("bad", [-1, 0.5, 1.0, Decimal("1.5"), True, False, None, "1", float("nan")])
def test_invalid_volume(bar, bad):
    bar["volume"] = bad
    with pytest.raises(BarValidationError, match="volume"):
        validate(bar)


@pytest.mark.parametrize(("opening", "high", "low", "close"), [
    (11, 10, 8, 9),   # open above high
    (9, 10, 8, 11),   # close above high
    (7, 10, 8, 9),    # open below low
    (9, 10, 8, 7),    # close below low
    (9, 8, 10, 9),    # inverted range
])
def test_inconsistent_prices(bar, opening, high, low, close):
    bar.update(open=opening, high=high, low=low, close=close)
    with pytest.raises(BarValidationError, match="Inconsistent"):
        validate(bar)


@pytest.mark.parametrize("bad", [
    None, 123, "2026-01-15T14:30:00Z", START.replace(tzinfo=None),
    START.replace(tzinfo=tzinfo()), datetime.min.replace(tzinfo=timezone(timedelta(hours=1))),
])
def test_invalid_start_or_evaluation_time(bar, bad):
    with pytest.raises(BarValidationError, match="start"):
        validate({**bar, "start": bad})
    with pytest.raises(BarValidationError, match="evaluation_time"):
        validate(bar, bad)


def test_unrepresentable_end(bar):
    bar["start"] = datetime.max.replace(tzinfo=UTC)
    with pytest.raises(BarValidationError, match="end"):
        validate(bar)


@pytest.mark.parametrize("bad", [-TICK, None, 15, False])
def test_invalid_age_limit(bar, bad):
    with pytest.raises(BarValidationError, match="max_age"):
        validate(bar, limit=bad)


@pytest.mark.parametrize("when", [START - TICK, START, END - TICK])
def test_unfinished_or_future_bar(bar, when):
    with pytest.raises(BarValidationError, match="unfinished"):
        validate(bar, when)


@pytest.mark.parametrize("limit", [timedelta(0), LIMIT])
def test_inclusive_end_based_age(bar, limit):
    assert validate(bar, END, limit).start == START
    assert validate(bar, END + limit, limit).start == START
    with pytest.raises(BarValidationError, match="stale"):
        validate(bar, END + limit + TICK, limit)


def test_different_offsets_represent_the_same_instants(bar):
    bar["start"] = datetime(2026, 1, 15, 9, 30, tzinfo=timezone(timedelta(hours=-5)))
    result = validate(bar, END + LIMIT)
    assert result.start == START
    assert result.start.tzinfo is UTC


def test_repeated_local_hour_uses_elapsed_time(bar):
    eastern = ZoneInfo("America/New_York")
    bar["start"] = datetime(2026, 11, 1, 1, 59, fold=0, tzinfo=eastern)
    completion = datetime(2026, 11, 1, 1, 0, fold=1, tzinfo=eastern)
    assert validate(bar, completion, timedelta(0)).start == datetime(2026, 11, 1, 5, 59, tzinfo=UTC)


@pytest.mark.parametrize(("fold", "utc_hour"), [(0, 7), (1, 6)])
@pytest.mark.parametrize("field", ["start", "evaluation_time"])
def test_nonexistent_spring_time(bar, field, fold, utc_hour):
    gap = datetime(2026, 3, 8, 2, 30, tzinfo=ZoneInfo("America/New_York"), fold=fold)
    projected = datetime(2026, 3, 8, utc_hour, 30, tzinfo=UTC)
    assert gap.astimezone(UTC) == projected

    # The old conversion puts the bar exactly at completion in either case.
    start = projected if field == "start" else projected - timedelta(minutes=1)
    end = start + timedelta(minutes=1)
    bar["start"] = start
    assert validate(bar, end, timedelta(0)).start == start

    if field == "start":
        bar["start"] = gap
    else:
        end = gap
    with pytest.raises(BarValidationError, match=field):
        validate(bar, end, timedelta(0))


@pytest.mark.parametrize(("local", "expected"), [
    (datetime(2026, 3, 8, 1, 59, 59, 999999), datetime(2026, 3, 8, 6, 59, 59, 999999, tzinfo=UTC)),
    (datetime(2026, 3, 8, 3, 0), datetime(2026, 3, 8, 7, 0, tzinfo=UTC)),
])
def test_valid_spring_boundaries(bar, local, expected):
    bar["start"] = local.replace(tzinfo=ZoneInfo("America/New_York"))
    assert validate(bar, expected + timedelta(minutes=1), timedelta(0)).start == expected


def test_completed_bar_spans_spring_gap(bar):
    eastern = ZoneInfo("America/New_York")
    bar["start"] = datetime(2026, 3, 8, 1, 59, tzinfo=eastern)
    end = datetime(2026, 3, 8, 3, 0, tzinfo=eastern)
    assert validate(bar, end, timedelta(0)).start == datetime(2026, 3, 8, 6, 59, tzinfo=UTC)


@pytest.mark.parametrize(("fold", "utc_hour"), [(0, 5), (1, 6)])
def test_both_fall_occurrences(bar, fold, utc_hour):
    eastern = ZoneInfo("America/New_York")
    bar["start"] = datetime(2026, 11, 1, 1, 30, tzinfo=eastern, fold=fold)
    end = datetime(2026, 11, 1, 1, 31, tzinfo=eastern, fold=fold)
    assert validate(bar, end, timedelta(0)).start == datetime(2026, 11, 1, utc_hour, 30, tzinfo=UTC)


@pytest.mark.parametrize("zone", [UTC, timezone(timedelta(hours=5, minutes=30))])
def test_ordinary_times_preserve_microseconds(bar, zone):
    start = START.replace(microsecond=123456)
    bar["start"] = start.astimezone(zone)
    end = (start + timedelta(minutes=1)).astimezone(zone)
    result = validate(bar, end, timedelta(0))
    assert result.start == start
    assert result.start.tzinfo is UTC
