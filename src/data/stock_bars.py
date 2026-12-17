"""Offline validation of one-minute SPY and QQQ stock bars."""

from collections.abc import Mapping
from dataclasses import dataclass, fields
from datetime import UTC, datetime, timedelta
from decimal import Decimal


class BarValidationError(ValueError):
    """A bar or its evaluation window is invalid."""


@dataclass(frozen=True, slots=True)
class StockBar:
    """A one-minute observation with a UTC start and decimal prices."""

    symbol: str
    start: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int


def _utc(value: object, name: str) -> datetime:
    try:
        if type(value) is not datetime or value.utcoffset() is None:
            raise ValueError
        normalized = value.astimezone(UTC)
        reconstructed = normalized.astimezone(value.tzinfo)
    except (OverflowError, ValueError, TypeError, NotImplementedError):
        raise BarValidationError(f"{name} must be a timezone-aware datetime convertible to UTC") from None

    # A gap changes the wall clock on round-trip. Both folds of a repeated
    # hour keep their local time but normalize to different UTC instants.
    if reconstructed.replace(tzinfo=None) != value.replace(tzinfo=None):
        raise BarValidationError(f"{name} is a nonexistent local time")
    return normalized


def _price(value: object, name: str) -> Decimal:
    # Exact types exclude booleans. Use a float's decimal spelling for comparisons.
    if type(value) is int:
        value = Decimal(value)
    elif type(value) is float:
        value = Decimal(str(value))
    if type(value) is not Decimal or not value.is_finite() or value <= 0:
        raise BarValidationError(f"{name} must be a positive finite price")
    return value


def validate_stock_bar(
    bar: Mapping[str, object], *, evaluation_time: datetime, max_age: timedelta
) -> StockBar:
    """Validate a mapping with the StockBar fields at a caller-supplied instant.

    Prices accept int, float or Decimal. Volume counts whole shares. The
    permitted window includes both the bar's end and the maximum age boundary.
    """
    if not isinstance(bar, Mapping):
        raise BarValidationError("Expected a stock bar mapping")
    for field in fields(StockBar):
        if field.name not in bar:
            raise BarValidationError(f"Missing {field.name} field")

    symbol = bar["symbol"]
    if type(symbol) is not str or symbol not in ("SPY", "QQQ"):
        raise BarValidationError("Unsupported stock symbol")

    start = _utc(bar["start"], "start")
    evaluated = _utc(evaluation_time, "evaluation_time")
    if type(max_age) is not timedelta or max_age < timedelta(0):
        raise BarValidationError("max_age must be a non-negative timedelta")
    try:
        end = start + timedelta(minutes=1)
    except OverflowError:
        raise BarValidationError("Bar end is outside the datetime range") from None
    if evaluated < end:
        raise BarValidationError("Bar is unfinished")
    if evaluated - end > max_age:
        raise BarValidationError("Bar is stale")

    opening = _price(bar["open"], "open")
    high = _price(bar["high"], "high")
    low = _price(bar["low"], "low")
    close = _price(bar["close"], "close")
    if not (low <= opening <= high and low <= close <= high):
        raise BarValidationError("Inconsistent bar prices")

    volume = bar["volume"]
    if type(volume) is not int or volume < 0:
        raise BarValidationError("volume must be a non-negative integer")
    return StockBar(symbol, start, opening, high, low, close, volume)
