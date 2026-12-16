"""Offline validation of the development template and paper trading policy."""

from dataclasses import dataclass, field, fields
import json
import math
from pathlib import Path
import re

_ROOT = Path(__file__).resolve().parents[1]


class ConfigurationError(ValueError):
    """A configuration source is missing, invalid or unsafe."""


@dataclass(frozen=True, slots=True)
class ApplicationSettings:
    app_name: str = field(repr=False)
    app_env: str
    log_level: str


@dataclass(frozen=True, slots=True)
class BrokerSettings:
    base_url: str


@dataclass(frozen=True, slots=True)
class MarketDataSettings:
    stock_data_feed: str
    options_data_feed: str


@dataclass(frozen=True, slots=True)
class TradingRestrictions:
    allow_0dte: bool
    allow_short_options: bool
    allow_option_spreads: bool
    allow_margin: bool
    allow_model_to_modify_risk_limits: bool
    allow_automatic_live_promotion: bool


@dataclass(frozen=True, slots=True)
class SafetyControls:
    kill_switch_active: bool
    block_on_missing_data: bool
    block_on_stale_data: bool
    block_on_api_error: bool
    block_on_abnormal_spread: bool
    require_validated_model: bool


@dataclass(frozen=True, slots=True)
class RiskLimits:
    max_risk_per_trade_usd: int | float | None
    max_daily_loss_usd: int | float | None
    max_open_positions: int | None
    max_contracts_per_trade: int | None

    @property
    def configured(self) -> bool:
        """Completeness alone never grants permission to execute orders."""
        return all(getattr(self, field.name) is not None for field in fields(self))


@dataclass(frozen=True, slots=True)
class TradingPolicy:
    trading_mode: str
    live_trading_enabled: bool
    order_execution_enabled: bool
    allowed_underlyings: tuple[str, ...]
    allowed_decisions: tuple[str, ...]
    restrictions: TradingRestrictions
    risk_limits: RiskLimits
    safety: SafetyControls


@dataclass(frozen=True, slots=True)
class Configuration:
    application: ApplicationSettings
    broker: BrokerSettings
    market_data: MarketDataSettings
    policy: TradingPolicy


def _check_filename(path: Path, label: str) -> None:
    name = path.name.casefold()
    if name.startswith(".env") and name != ".env.example":
        raise ConfigurationError(f"{label}: credential filename prohibited")


def _read(path: Path, label: str) -> str:
    _check_filename(path, label)
    try:
        resolved = path.resolve(strict=True)
        _check_filename(resolved, label)
        return resolved.read_text(encoding="utf-8")
    except ConfigurationError:
        raise
    except (OSError, ValueError):
        raise ConfigurationError(f"{label}: cannot read UTF-8 file") from None


# These are required values, never fallbacks for missing settings.
_REQUIRED = {
    "APP_ENV": "development",
    "TRADING_MODE": "paper",
    "LIVE_TRADING_ENABLED": "false",
    "ORDER_EXECUTION_ENABLED": "false",
    "ALPACA_API_KEY": "",
    "ALPACA_SECRET_KEY": "",
    "ALPACA_BASE_URL": "https://paper-api.alpaca.markets",
    "STOCK_DATA_FEED": "iex",
    "OPTIONS_DATA_FEED": "indicative",
}


def _template(text: str) -> dict[str, str]:
    """Accept literal assignments and full-line comments only."""
    values = {}
    expected = _REQUIRED.keys() | {"APP_NAME", "LOG_LEVEL"}
    for number, line in enumerate(text.split("\n"), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, separator, value = line.partition("=")
        if not separator or key not in expected:
            raise ConfigurationError(f"Environment template line {number}: invalid assignment or unknown key")
        if key in values:
            raise ConfigurationError(f"Environment template: duplicate {key}")
        values[key] = value
    missing = expected - values.keys()
    if missing:
        raise ConfigurationError(f"Environment template: missing {min(missing)}")
    for key, required in _REQUIRED.items():
        if values[key] != required:
            raise ConfigurationError(f"Environment template: invalid {key}")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", values["APP_NAME"]):
        raise ConfigurationError("Environment template: invalid APP_NAME")
    if values["LOG_LEVEL"] not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
        raise ConfigurationError("Environment template: invalid LOG_LEVEL")
    return values


def _unique(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ConfigurationError("Trading policy: duplicate JSON key")
        result[key] = value
    return result


def _finite(token: str) -> float:
    number = float(token)
    if not math.isfinite(number):
        raise ConfigurationError("Trading policy: non-finite number")
    return number


def _section(value: object, schema: type, label: str) -> dict:
    if not isinstance(value, dict):
        raise ConfigurationError(f"{label}: expected a JSON object")
    expected = {field.name for field in fields(schema)}
    missing = expected - value.keys()
    if missing:
        raise ConfigurationError(f"{label}: missing {min(missing)}")
    if value.keys() - expected:
        raise ConfigurationError(f"{label}: unexpected setting")
    return value


def _choices(data: dict, key: str, expected: set[str]) -> tuple[str, ...]:
    items = data[key]
    if (not isinstance(items, list) or len(items) != len(expected)
            or not all(isinstance(item, str) for item in items) or set(items) != expected):
        raise ConfigurationError(f"Trading policy: invalid or duplicate entries in {key}")
    return tuple(items)


def _policy(text: str) -> TradingPolicy:
    try:
        raw = json.loads(text, object_pairs_hook=_unique, parse_float=_finite, parse_constant=_finite)
    except ConfigurationError:
        raise
    except (ValueError, RecursionError):
        raise ConfigurationError("Trading policy: malformed JSON") from None

    data = _section(raw, TradingPolicy, "Trading policy")
    # Both sources must independently match the same fixed development mode.
    if data["trading_mode"] != "paper":
        raise ConfigurationError("Trading policy: trading_mode must be paper")
    for key in ("live_trading_enabled", "order_execution_enabled"):
        if data[key] is not False:
            raise ConfigurationError(f"Trading policy: {key} must be false")

    restrictions = _section(data["restrictions"], TradingRestrictions, "restrictions")
    safety = _section(data["safety"], SafetyControls, "safety")
    for group, required in ((restrictions, False), (safety, True)):
        for key, value in group.items():
            if value is not required:
                raise ConfigurationError(f"Trading policy: {key} must be {required}")

    limits = _section(data["risk_limits"], RiskLimits, "risk_limits")
    for key, value in limits.items():
        if value is None:
            continue
        monetary = key in {"max_risk_per_trade_usd", "max_daily_loss_usd"}
        allowed = (int, float) if monetary else (int,)
        if type(value) not in allowed or value <= 0:
            kind = "number" if monetary else "integer"
            raise ConfigurationError(f"risk_limits.{key}: expected a positive {kind} or null")

    return TradingPolicy(
        trading_mode=data["trading_mode"],
        live_trading_enabled=data["live_trading_enabled"],
        order_execution_enabled=data["order_execution_enabled"],
        allowed_underlyings=_choices(data, "allowed_underlyings", {"SPY", "QQQ"}),
        allowed_decisions=_choices(data, "allowed_decisions", {"BUY_CALL", "BUY_PUT", "NO_TRADE"}),
        restrictions=TradingRestrictions(**restrictions),
        risk_limits=RiskLimits(**limits),
        safety=SafetyControls(**safety),
    )


def load_configuration(
    env_path: str | Path = _ROOT / ".env.example",
    policy_path: str | Path = _ROOT / "config" / "trading_policy.json",
) -> Configuration:
    """Load trusted, non-sensitive files only. Filename checks cannot detect all secrets."""
    env = _template(_read(Path(env_path), "Environment template"))
    policy = _policy(_read(Path(policy_path), "Trading policy"))
    return Configuration(
        application=ApplicationSettings(env["APP_NAME"], env["APP_ENV"], env["LOG_LEVEL"]),
        broker=BrokerSettings(env["ALPACA_BASE_URL"]),
        market_data=MarketDataSettings(env["STOCK_DATA_FEED"], env["OPTIONS_DATA_FEED"]),
        policy=policy,
    )
