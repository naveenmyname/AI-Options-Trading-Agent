"""Synthetic runtime requests only. No configuration files or broker access."""

from dataclasses import FrozenInstanceError, replace

import pytest

from src.configuration import (
    ApplicationSettings,
    BrokerSettings,
    Configuration,
    MarketDataSettings,
    RiskLimits,
    SafetyControls,
    TradingPolicy,
    TradingRestrictions,
)
from src.risk.runtime_safety import SafetyDecision, SafetyReason, evaluate_order_execution


@pytest.fixture
def config() -> Configuration:
    """Reproduce the development settings entirely in memory."""
    return Configuration(
        application=ApplicationSettings("test", "development", "INFO"),
        broker=BrokerSettings("https://paper-api.alpaca.markets"),
        market_data=MarketDataSettings("iex", "indicative"),
        policy=TradingPolicy(
            trading_mode="paper",
            live_trading_enabled=False,
            order_execution_enabled=False,
            allowed_underlyings=("SPY", "QQQ"),
            allowed_decisions=("BUY_CALL", "BUY_PUT", "NO_TRADE"),
            restrictions=TradingRestrictions(
                allow_0dte=False,
                allow_short_options=False,
                allow_option_spreads=False,
                allow_margin=False,
                allow_model_to_modify_risk_limits=False,
                allow_automatic_live_promotion=False,
            ),
            risk_limits=RiskLimits(None, None, None, None),
            safety=SafetyControls(
                kill_switch_active=True,
                block_on_missing_data=True,
                block_on_stale_data=True,
                block_on_api_error=True,
                block_on_abnormal_spread=True,
                require_validated_model=True,
            ),
        ),
    )


def with_policy(config, **changes):
    return replace(config, policy=replace(config.policy, **changes))


def denied(config, underlying="SPY", decision="BUY_CALL"):
    result = evaluate_order_execution(config, underlying, decision)
    assert isinstance(result, SafetyDecision)
    assert result.allowed is False
    assert not result
    assert result.reasons[0] is SafetyReason.DEVELOPMENT_PHASE_LOCK
    assert len(set(result.reasons)) == len(result.reasons)
    assert all(type(reason) is SafetyReason for reason in result.reasons)
    return result


@pytest.mark.parametrize("underlying", ["SPY", "QQQ"])
@pytest.mark.parametrize("decision", ["BUY_CALL", "BUY_PUT"])
def test_default_denial(config, underlying, decision):
    assert denied(config, underlying, decision).reasons == (
        SafetyReason.DEVELOPMENT_PHASE_LOCK,
        SafetyReason.ORDER_EXECUTION_DISABLED,
        SafetyReason.KILL_SWITCH_ACTIVE,
        SafetyReason.UNDEFINED_RISK_LIMITS,
    )


def test_no_trade_is_not_an_order(config):
    reasons = denied(config, "QQQ", "NO_TRADE").reasons
    assert SafetyReason.NO_TRADE_REQUESTED in reasons
    assert SafetyReason.INVALID_TRADING_DECISION not in reasons


def test_immutable_deterministic_denial(config):
    first = denied(config)
    assert first == denied(config)
    assert first.reasons[0].value == "development_phase_lock"
    with pytest.raises(FrozenInstanceError):
        first.allowed = True
    with pytest.raises(FrozenInstanceError):
        first.reasons = ()
    with pytest.raises(TypeError):
        first.reasons[0] = SafetyReason.INVALID_CONFIGURATION
    with pytest.raises(TypeError):
        SafetyDecision(allowed=True)
    assert SafetyDecision().reasons == (SafetyReason.DEVELOPMENT_PHASE_LOCK,)


class TextSubclass(str):
    """An otherwise matching string must still have the expected exact type."""


@pytest.mark.parametrize("mode", ["live", "PAPER", None, [], TextSubclass("paper")])
def test_paper_only(config, mode):
    result = denied(with_policy(config, trading_mode=mode))
    assert SafetyReason.UNSAFE_TRADING_MODE in result.reasons


@pytest.mark.parametrize("url", [
    "https://api.alpaca.markets",
    "https://paper-api.alpaca.markets/",
    "https://paper-api.alpaca.markets.example.invalid",
    "http://paper-api.alpaca.markets",
    None, 1, [], TextSubclass("https://paper-api.alpaca.markets"),
])
def test_exact_paper_endpoint(config, url):
    result = denied(replace(config, broker=BrokerSettings(url)))
    assert SafetyReason.INVALID_BROKER_ENDPOINT in result.reasons


@pytest.mark.parametrize("value", [True, 0, 1, "false", None, []])
def test_live_flag(config, value):
    result = denied(with_policy(config, live_trading_enabled=value))
    assert SafetyReason.LIVE_TRADING_PROHIBITED in result.reasons


@pytest.mark.parametrize("value", [True, 0, 1, "false", None, []])
def test_execution_flag(config, value):
    result = denied(with_policy(config, order_execution_enabled=value))
    assert SafetyReason.UNSAFE_EXECUTION_CONFIGURATION in result.reasons
    assert SafetyReason.ORDER_EXECUTION_DISABLED not in result.reasons


@pytest.mark.parametrize("name", [
    "allow_0dte", "allow_short_options", "allow_option_spreads", "allow_margin",
    "allow_model_to_modify_risk_limits", "allow_automatic_live_promotion",
])
@pytest.mark.parametrize("value", [True, 0, "false", None])
def test_each_restriction(config, name, value):
    restrictions = replace(config.policy.restrictions, **{name: value})
    result = denied(with_policy(config, restrictions=restrictions))
    assert SafetyReason.UNSAFE_TRADING_RESTRICTIONS in result.reasons


@pytest.mark.parametrize("name", [
    "kill_switch_active", "block_on_missing_data", "block_on_stale_data",
    "block_on_api_error", "block_on_abnormal_spread", "require_validated_model",
])
@pytest.mark.parametrize("value", [False, 1, "true", None])
def test_each_safety_control(config, name, value):
    safety = replace(config.policy.safety, **{name: value})
    reasons = denied(with_policy(config, safety=safety)).reasons
    assert SafetyReason.UNSAFE_SAFETY_CONTROLS in reasons
    if name == "kill_switch_active":
        assert SafetyReason.UNSAFE_KILL_SWITCH_CONFIGURATION in reasons
        assert SafetyReason.KILL_SWITCH_ACTIVE not in reasons
    else:
        assert SafetyReason.KILL_SWITCH_ACTIVE in reasons
        assert SafetyReason.UNSAFE_KILL_SWITCH_CONFIGURATION not in reasons


def test_combined_attempt_to_unlock(config):
    changed = with_policy(
        config,
        order_execution_enabled=True,
        safety=replace(config.policy.safety, kill_switch_active=False),
        risk_limits=RiskLimits(1, 2, 3, 4),
    )
    assert denied(changed).reasons == (
        SafetyReason.DEVELOPMENT_PHASE_LOCK,
        SafetyReason.UNSAFE_EXECUTION_CONFIGURATION,
        SafetyReason.UNSAFE_KILL_SWITCH_CONFIGURATION,
        SafetyReason.UNSAFE_SAFETY_CONTROLS,
    )


@pytest.mark.parametrize("symbols", [
    None, (), ("SPY",), ("SPY", "SPY"), ("SPY", "QQQ", "QQQ"), ("SPY", "IWM"),
    ("SPY", []), ("spy", "QQQ"), ["SPY", "QQQ"], (TextSubclass("SPY"), "QQQ"),
])
def test_invalid_universe(config, symbols):
    result = denied(with_policy(config, allowed_underlyings=symbols))
    assert SafetyReason.INVALID_TRADING_UNIVERSE in result.reasons


@pytest.mark.parametrize("decisions", [
    None, (), ("BUY_CALL", "BUY_PUT"), ("BUY_CALL", "BUY_PUT", "BUY_PUT"),
    ("BUY_CALL", "BUY_PUT", "SELL"), ("BUY_CALL", "BUY_PUT", {}),
    ["BUY_CALL", "BUY_PUT", "NO_TRADE"], ("BUY_CALL", "BUY_PUT", TextSubclass("NO_TRADE")),
])
def test_invalid_decision_universe(config, decisions):
    result = denied(with_policy(config, allowed_decisions=decisions))
    assert SafetyReason.INVALID_DECISION_UNIVERSE in result.reasons


def test_configuration_cannot_expand_either_universe(config):
    changed = with_policy(
        config,
        allowed_underlyings=("SPY", "QQQ", "IWM"),
        allowed_decisions=("BUY_CALL", "BUY_PUT", "NO_TRADE", "SELL"),
    )
    reasons = denied(changed, "IWM", "SELL").reasons
    assert SafetyReason.INVALID_TRADING_UNIVERSE in reasons
    assert SafetyReason.UNAUTHORIZED_UNDERLYING in reasons
    assert SafetyReason.INVALID_DECISION_UNIVERSE in reasons
    assert SafetyReason.INVALID_TRADING_DECISION in reasons


def test_exact_universes_are_order_independent(config):
    changed = with_policy(
        config,
        allowed_underlyings=("QQQ", "SPY"),
        allowed_decisions=("NO_TRADE", "BUY_PUT", "BUY_CALL"),
    )
    assert denied(changed) == denied(config)


@pytest.mark.parametrize("symbol", ["IWM", "spy", "SPY ", None, [], 1, TextSubclass("SPY")])
def test_invalid_proposed_symbol(config, symbol):
    assert SafetyReason.UNAUTHORIZED_UNDERLYING in denied(config, symbol).reasons


@pytest.mark.parametrize("decision", ["SELL", "buy_call", "", None, {}, 0, TextSubclass("BUY_PUT")])
def test_invalid_proposed_decision(config, decision):
    assert SafetyReason.INVALID_TRADING_DECISION in denied(config, decision=decision).reasons


@pytest.mark.parametrize("bad", [None, False, {}, [], object(), object.__new__(Configuration)])
def test_invalid_root_still_checks_request(bad):
    assert denied(bad, [], {}).reasons == (
        SafetyReason.DEVELOPMENT_PHASE_LOCK,
        SafetyReason.INVALID_CONFIGURATION,
        SafetyReason.UNAUTHORIZED_UNDERLYING,
        SafetyReason.INVALID_TRADING_DECISION,
    )


@pytest.mark.parametrize("name", [
    "application", "broker", "market_data", "policy", "restrictions", "risk_limits", "safety",
])
@pytest.mark.parametrize("kind", ["missing", "wrong_type", "uninitialized"])
def test_malformed_sections(config, name, kind):
    nested = name in ("restrictions", "risk_limits", "safety")
    parent = config.policy if nested else config
    schema = type(getattr(parent, name))
    bad = {"missing": None, "wrong_type": {}, "uninitialized": object.__new__(schema)}[kind]
    changed = replace(parent, **{name: bad})
    result = denied(replace(config, policy=changed) if nested else changed)
    assert SafetyReason.INVALID_CONFIGURATION in result.reasons


def test_one_uninitialized_slot(config):
    object.__delattr__(config.policy, "allowed_decisions")
    assert SafetyReason.INVALID_CONFIGURATION in denied(config).reasons


@pytest.mark.parametrize(("section", "name", "value"), [
    ("application", "app_name", []),
    ("application", "app_env", "production"),
    ("application", "log_level", None),
    ("market_data", "stock_data_feed", "sip"),
    ("market_data", "options_data_feed", []),
])
def test_malformed_context(config, section, name, value):
    changed = replace(getattr(config, section), **{name: value})
    result = denied(replace(config, **{section: changed}))
    assert SafetyReason.INVALID_CONFIGURATION in result.reasons


COUNTS = ("max_open_positions", "max_contracts_per_trade")
LIMITS = ("max_risk_per_trade_usd", "max_daily_loss_usd", *COUNTS)


@pytest.mark.parametrize("name", LIMITS)
def test_any_unset_limit_blocks(config, name):
    limits = replace(RiskLimits(1, 2, 3, 4), **{name: None})
    reasons = denied(with_policy(config, risk_limits=limits)).reasons
    assert SafetyReason.UNDEFINED_RISK_LIMITS in reasons
    assert SafetyReason.INVALID_RISK_LIMITS not in reasons


@pytest.mark.parametrize("name", LIMITS)
@pytest.mark.parametrize("value", [
    0, -1, True, False, float("nan"), float("inf"), -float("inf"), "1", [], {},
])
def test_complete_but_invalid_limits(config, name, value):
    limits = replace(RiskLimits(1, 2, 3, 4), **{name: value})
    assert limits.configured
    reasons = denied(with_policy(config, risk_limits=limits)).reasons
    assert SafetyReason.INVALID_RISK_LIMITS in reasons
    assert SafetyReason.UNDEFINED_RISK_LIMITS not in reasons


@pytest.mark.parametrize("name", COUNTS)
@pytest.mark.parametrize("value", [1.0, 1.5])
def test_counts_require_positive_integers(config, name, value):
    limits = replace(RiskLimits(1, 2, 3, 4), **{name: value})
    assert SafetyReason.INVALID_RISK_LIMITS in denied(with_policy(config, risk_limits=limits)).reasons


def test_partial_and_invalid_limits_coexist(config):
    reasons = denied(with_policy(config, risk_limits=RiskLimits(None, -0.5, 0, None))).reasons
    assert SafetyReason.UNDEFINED_RISK_LIMITS in reasons
    assert SafetyReason.INVALID_RISK_LIMITS in reasons


@pytest.mark.parametrize("limits", [RiskLimits(0.5, 1.25, 1, 2), RiskLimits(1, 10**400, 1, 2)])
def test_valid_limits_never_unlock(config, limits):
    assert denied(with_policy(config, risk_limits=limits)).reasons == (
        SafetyReason.DEVELOPMENT_PHASE_LOCK,
        SafetyReason.ORDER_EXECUTION_DISABLED,
        SafetyReason.KILL_SWITCH_ACTIVE,
    )


def test_no_supplied_values_in_result(config):
    marker = "synthetic-private-marker"
    changed = replace(config, broker=BrokerSettings(marker))
    changed = with_policy(changed, trading_mode=marker, risk_limits=RiskLimits(marker, 2, 3, 4))
    result = denied(changed, marker, marker)
    assert marker not in repr(result)
    assert marker not in str(result.reasons)
    assert SafetyReason.INVALID_BROKER_ENDPOINT in result.reasons
    assert SafetyReason.UNSAFE_TRADING_MODE in result.reasons
    assert SafetyReason.INVALID_RISK_LIMITS in result.reasons
