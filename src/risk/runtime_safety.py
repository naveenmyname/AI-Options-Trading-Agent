"""Offline execution checks. No decision in this phase can authorize an order."""

from dataclasses import dataclass, field, fields
from enum import StrEnum, auto
import math
import re
from typing import Literal

from ..configuration import (
    ApplicationSettings,
    BrokerSettings,
    Configuration,
    MarketDataSettings,
    RiskLimits,
    SafetyControls,
    TradingPolicy,
    TradingRestrictions,
)


class SafetyReason(StrEnum):
    """Stable lowercase codes, ordered for deterministic reporting."""

    DEVELOPMENT_PHASE_LOCK = auto()
    INVALID_CONFIGURATION = auto()
    UNSAFE_TRADING_MODE = auto()
    LIVE_TRADING_PROHIBITED = auto()
    INVALID_BROKER_ENDPOINT = auto()
    ORDER_EXECUTION_DISABLED = auto()
    UNSAFE_EXECUTION_CONFIGURATION = auto()
    KILL_SWITCH_ACTIVE = auto()
    UNSAFE_KILL_SWITCH_CONFIGURATION = auto()
    UNDEFINED_RISK_LIMITS = auto()
    INVALID_RISK_LIMITS = auto()
    INVALID_TRADING_UNIVERSE = auto()
    UNAUTHORIZED_UNDERLYING = auto()
    INVALID_DECISION_UNIVERSE = auto()
    INVALID_TRADING_DECISION = auto()
    NO_TRADE_REQUESTED = auto()
    UNSAFE_TRADING_RESTRICTIONS = auto()
    UNSAFE_SAFETY_CONTROLS = auto()


@dataclass(frozen=True, slots=True)
class SafetyDecision:
    """A denial with unique reason codes. There is no permission argument."""

    reasons: tuple[SafetyReason, ...] = ()
    allowed: Literal[False] = field(default=False, init=False)

    def __post_init__(self) -> None:
        codes = {SafetyReason.DEVELOPMENT_PHASE_LOCK, *self.reasons}
        ordered = tuple(reason for reason in SafetyReason if reason in codes)
        object.__setattr__(self, "reasons", ordered)

    def __bool__(self) -> bool:
        return self.allowed


_UNDERLYINGS = frozenset({"SPY", "QQQ"})
_DECISIONS = frozenset({"BUY_CALL", "BUY_PUT", "NO_TRADE"})
_PAPER_URL = "https://paper-api.alpaca.markets"


def _complete(value: object, schema: type) -> bool:
    """Reject lookalikes and uninitialized slots before accessing a section."""
    return type(value) is schema and all(hasattr(value, f.name) for f in fields(schema))


def _valid_context(app: ApplicationSettings, feeds: MarketDataSettings) -> bool:
    return (
        _complete(app, ApplicationSettings)
        and type(app.app_name) is str
        and re.fullmatch(r"[A-Za-z0-9_.-]+", app.app_name) is not None
        and type(app.app_env) is str and app.app_env == "development"
        and type(app.log_level) is str
        and app.log_level in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
        and _complete(feeds, MarketDataSettings)
        and type(feeds.stock_data_feed) is str and feeds.stock_data_feed == "iex"
        and type(feeds.options_data_feed) is str and feeds.options_data_feed == "indicative"
    )


def _exact_universe(values: object, approved: frozenset[str]) -> bool:
    # Check types before hashing. Even a tuple can contain lists or other objects.
    return (
        type(values) is tuple
        and len(values) == len(approved)
        and all(type(value) is str for value in values)
        and frozenset(values) == approved
    )


def _check_limits(limits: RiskLimits, reasons: set[SafetyReason]) -> None:
    if not _complete(limits, RiskLimits):
        reasons.update((SafetyReason.INVALID_CONFIGURATION, SafetyReason.INVALID_RISK_LIMITS))
        return

    money = (limits.max_risk_per_trade_usd, limits.max_daily_loss_usd)
    counts = (limits.max_open_positions, limits.max_contracts_per_trade)
    if any(value is None for value in (*money, *counts)):
        reasons.add(SafetyReason.UNDEFINED_RISK_LIMITS)

    # Exact types exclude booleans. Integers need no conversion to float.
    for value in money:
        if value is None or (type(value) is int and value > 0):
            continue
        if type(value) is not float or not math.isfinite(value) or value <= 0:
            reasons.add(SafetyReason.INVALID_RISK_LIMITS)
    for value in counts:
        if value is not None and (type(value) is not int or value <= 0):
            reasons.add(SafetyReason.INVALID_RISK_LIMITS)


def _check_policy(policy: TradingPolicy, reasons: set[SafetyReason]) -> None:
    if not _complete(policy, TradingPolicy):
        reasons.add(SafetyReason.INVALID_CONFIGURATION)
        return

    if type(policy.trading_mode) is not str or policy.trading_mode != "paper":
        reasons.add(SafetyReason.UNSAFE_TRADING_MODE)
    if policy.live_trading_enabled is not False:
        reasons.add(SafetyReason.LIVE_TRADING_PROHIBITED)
    if policy.order_execution_enabled is False:
        reasons.add(SafetyReason.ORDER_EXECUTION_DISABLED)
    else:
        reasons.add(SafetyReason.UNSAFE_EXECUTION_CONFIGURATION)

    if not _exact_universe(policy.allowed_underlyings, _UNDERLYINGS):
        reasons.add(SafetyReason.INVALID_TRADING_UNIVERSE)
    if not _exact_universe(policy.allowed_decisions, _DECISIONS):
        reasons.add(SafetyReason.INVALID_DECISION_UNIVERSE)

    restrictions = policy.restrictions
    if not _complete(restrictions, TradingRestrictions):
        reasons.update((SafetyReason.INVALID_CONFIGURATION, SafetyReason.UNSAFE_TRADING_RESTRICTIONS))
    elif any(getattr(restrictions, f.name) is not False for f in fields(TradingRestrictions)):
        reasons.add(SafetyReason.UNSAFE_TRADING_RESTRICTIONS)

    safety = policy.safety
    if not _complete(safety, SafetyControls):
        reasons.update((SafetyReason.INVALID_CONFIGURATION, SafetyReason.UNSAFE_SAFETY_CONTROLS))
    else:
        if safety.kill_switch_active is True:
            reasons.add(SafetyReason.KILL_SWITCH_ACTIVE)
        else:
            reasons.add(SafetyReason.UNSAFE_KILL_SWITCH_CONFIGURATION)
        if any(getattr(safety, f.name) is not True for f in fields(SafetyControls)):
            reasons.add(SafetyReason.UNSAFE_SAFETY_CONTROLS)

    _check_limits(policy.risk_limits, reasons)


def evaluate_order_execution(
    config: Configuration, underlying: str, decision: str
) -> SafetyDecision:
    """Deny every request and independently diagnose its configuration and intent."""
    reasons: set[SafetyReason] = set()
    if not _complete(config, Configuration):
        reasons.add(SafetyReason.INVALID_CONFIGURATION)
    else:
        if not _valid_context(config.application, config.market_data):
            reasons.add(SafetyReason.INVALID_CONFIGURATION)
        broker = config.broker
        if not _complete(broker, BrokerSettings):
            reasons.update((SafetyReason.INVALID_CONFIGURATION, SafetyReason.INVALID_BROKER_ENDPOINT))
        elif type(broker.base_url) is not str or broker.base_url != _PAPER_URL:
            reasons.add(SafetyReason.INVALID_BROKER_ENDPOINT)
        _check_policy(config.policy, reasons)

    # The proposal must satisfy the fixed universe even when the policy is corrupt.
    if type(underlying) is not str or underlying not in _UNDERLYINGS:
        reasons.add(SafetyReason.UNAUTHORIZED_UNDERLYING)
    if type(decision) is not str or decision not in _DECISIONS:
        reasons.add(SafetyReason.INVALID_TRADING_DECISION)
    elif decision == "NO_TRADE":
        reasons.add(SafetyReason.NO_TRADE_REQUESTED)

    return SafetyDecision(tuple(reasons))
