"""Offline validation using disposable copies of the foundation files."""

from dataclasses import FrozenInstanceError
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from src.configuration import ConfigurationError, load_configuration

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def files():
    with TemporaryDirectory(dir=ROOT) as directory:
        env = Path(directory) / "template.txt"
        policy = Path(directory) / "policy.json"
        env.write_bytes((ROOT / ".env.example").read_bytes())
        policy.write_bytes((ROOT / "config/trading_policy.json").read_bytes())
        yield env, policy


def change(files, section, key, value):
    path = files[1]
    data = json.loads(path.read_text(encoding="utf-8"))
    target = data[section] if section else data
    if value is ...:
        del target[key]
    else:
        target[key] = value
    path.write_text(json.dumps(data), encoding="utf-8")


def test_development(files, monkeypatch):
    monkeypatch.chdir(files[0].parent)
    monkeypatch.setenv("TRADING_MODE", "live")
    monkeypatch.setenv("APP_NAME", "override")
    config = load_configuration()
    assert config == load_configuration(*files)
    assert config.application.app_name == "AI-Options-Trading-Agent"
    assert config.broker.base_url == "https://paper-api.alpaca.markets"
    assert config.market_data.stock_data_feed == "iex"
    assert config.market_data.options_data_feed == "indicative"
    assert config.policy.trading_mode == "paper"
    assert config.policy.safety.kill_switch_active
    assert not config.policy.live_trading_enabled
    assert not config.policy.order_execution_enabled
    assert not config.policy.risk_limits.configured
    with pytest.raises(FrozenInstanceError):
        config.policy.order_execution_enabled = True


@pytest.mark.parametrize("index", [0, 1])
def test_missing_file(files, index):
    files[index].unlink()
    with pytest.raises(ConfigurationError, match="cannot read"):
        load_configuration(*files)


@pytest.mark.parametrize(("old", "new"), [
    ("APP_ENV=development", "invalid"),
    ("APP_ENV=development", "APP_ENV=production"),
    ("LOG_LEVEL=INFO", "LOG_LEVEL="),
    ("APP_NAME=AI-Options-Trading-Agent", "APP_NAME="),
    ("TRADING_MODE=paper", "TRADING_MODE=live"),
    ("LIVE_TRADING_ENABLED=false", "LIVE_TRADING_ENABLED=true"),
    ("ORDER_EXECUTION_ENABLED=false", "ORDER_EXECUTION_ENABLED=true"),
    ("LIVE_TRADING_ENABLED=false", "LIVE_TRADING_ENABLED=0"),
    ("https://paper-api.alpaca.markets", "https://api.alpaca.markets"),
    ("https://paper-api.alpaca.markets", "https://paper-api.alpaca.markets/"),
    ("iex", "sip"),
    ("indicative", "opra"),
    ("iex", "$STOCK_DATA_FEED"),
    ("ORDER_EXECUTION_ENABLED=false", ""),
    ("ALPACA_SECRET_KEY=", ""),
    ("ALPACA_SECRET_KEY=", "ALPACA_SECRET_KEY=synthetic-marker"),
    ("ALPACA_API_KEY=", "ALPACA_API_KEY=synthetic-marker"),
    ("LOG_LEVEL=INFO", "LOG_LEVEL=INFO\nLOG_LEVEL=INFO"),
    ("LOG_LEVEL=INFO", "LOG_LEVEL=INFO\nEXTRA=synthetic-marker"),
])
def test_invalid_template(files, old, new):
    path = files[0]
    path.write_text(path.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
    with pytest.raises(ConfigurationError, match="Environment template") as error:
        load_configuration(*files)
    assert "synthetic-marker" not in str(error.value)


@pytest.mark.parametrize("text", [
    "{synthetic-marker", "[]", "null", '{"a":1,"a":2}',
    '{"safety":{"kill_switch_active":false,"kill_switch_active":true}}',
])
def test_bad_json(files, text):
    files[1].write_text(text, encoding="utf-8")
    reason = "duplicate" if text.endswith("}") else "Trading policy"
    with pytest.raises(ConfigurationError, match=reason) as error:
        load_configuration(*files)
    assert "synthetic-marker" not in str(error.value)


@pytest.mark.parametrize(("section", "key", "value"), [
    ("", "trading_mode", "live"),
    ("", "safety", None),
    ("", "risk_limits", []),
    ("", "restrictions", ...),
    ("", "extra", True),
    ("restrictions", "allow_margin", ...),
    ("safety", "block_on_api_error", ...),
    ("safety", "extra", False),
    ("risk_limits", "max_open_positions", ...),
    ("risk_limits", "extra", None),
    ("", "allowed_underlyings", ["SPY", "IWM"]),
    ("", "allowed_underlyings", ["SPY", "QQQ", "SPY"]),
    ("", "allowed_underlyings", ["SPY", []]),
    ("", "allowed_decisions", ["BUY_CALL", "BUY_PUT", "SELL"]),
    ("", "allowed_decisions", ["BUY_CALL", "BUY_PUT", "NO_TRADE", "NO_TRADE"]),
    ("", "allowed_decisions", ["NO_TRADE"]),
])
def test_invalid_policy(files, section, key, value):
    change(files, section, key, value)
    with pytest.raises(ConfigurationError):
        load_configuration(*files)


@pytest.mark.parametrize(("section", "key"), [
    ("", "live_trading_enabled"),
    ("", "order_execution_enabled"),
    ("restrictions", "allow_0dte"),
    ("restrictions", "allow_short_options"),
    ("restrictions", "allow_option_spreads"),
    ("restrictions", "allow_margin"),
    ("restrictions", "allow_model_to_modify_risk_limits"),
    ("restrictions", "allow_automatic_live_promotion"),
    ("safety", "kill_switch_active"),
    ("safety", "block_on_missing_data"),
    ("safety", "block_on_stale_data"),
    ("safety", "block_on_api_error"),
    ("safety", "block_on_abnormal_spread"),
    ("safety", "require_validated_model"),
])
def test_each_boolean_independently(files, section, key):
    required = section == "safety"
    for invalid in (not required, int(required), str(required).lower(), None):
        change(files, section, key, invalid)
        with pytest.raises(ConfigurationError, match=key):
            load_configuration(*files)


COUNTS = ("max_open_positions", "max_contracts_per_trade")
LIMITS = ("max_risk_per_trade_usd", "max_daily_loss_usd", *COUNTS)


@pytest.mark.parametrize("key", LIMITS)
@pytest.mark.parametrize("value", [0, -1, True, False, "1", [], float("nan"), float("inf"), -float("inf")])
def test_invalid_limit(files, key, value):
    change(files, "risk_limits", key, value)
    with pytest.raises(ConfigurationError):
        load_configuration(*files)


@pytest.mark.parametrize("key", COUNTS)
@pytest.mark.parametrize("value", [1.0, 1.5])
def test_integer_required(files, key, value):
    change(files, "risk_limits", key, value)
    with pytest.raises(ConfigurationError, match=key):
        load_configuration(*files)


def test_float_overflow(files):
    path = files[1]
    path.write_text(path.read_text(encoding="utf-8").replace("null", "1e999", 1), encoding="utf-8")
    with pytest.raises(ConfigurationError, match="non-finite"):
        load_configuration(*files)


def test_limits_never_enable_execution(files):
    for key, value in zip(LIMITS, (0.5, 2, 1, 1), strict=True):
        change(files, "risk_limits", key, value)
        policy = load_configuration(*files).policy
        assert policy.risk_limits.configured == (key == LIMITS[-1])
        assert not policy.order_execution_enabled
        assert policy.safety.kill_switch_active


def watch_reads(monkeypatch):
    reads = []
    original = Path.read_text

    def record(path, *args, **kwargs):
        reads.append(path)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", record)
    return reads


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize("name", [
    ".env", ".env.local", ".env.paper", ".env.production", ".env.development",
    ".ENV.PAPER", ".EnV.LoCaL", ".ENV", ".env.example.bak", ".env.custom",
])
def test_block_before_read(files, monkeypatch, index, name):
    paths = list(files)
    paths[index] = files[index].with_name(name)
    reads = watch_reads(monkeypatch)
    with pytest.raises(ConfigurationError, match="credential filename prohibited") as error:
        load_configuration(*paths)
    assert name not in str(error.value)
    assert reads == [path.resolve() for path in files[:index]]


@pytest.mark.parametrize("name", [".env.example", ".ENV.Example", "settings.txt"])
def test_allowed_template_names(files, name):
    template = files[0].with_name(name)
    template.write_bytes(files[0].read_bytes())
    assert load_configuration(template, files[1]) == load_configuration(*files)


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize("blocked_alias", [False, True])
def test_link_checks_both_names(files, monkeypatch, index, blocked_alias):
    source = files[index]
    alias = source.with_name(".env" if blocked_alias else "alias.txt")
    target = source.with_name(".env.example" if blocked_alias else ".EnV.Paper")
    target.write_bytes(source.read_bytes())
    try:
        alias.symlink_to(target)
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314 and not isinstance(exc, PermissionError):
            raise
        # Windows may require a privilege to create links. Simulate resolution only.
        print("Using mocked link resolution")
        resolve = Path.resolve
        monkeypatch.setattr(
            Path, "resolve",
            lambda path, strict=False: target if path == alias else resolve(path, strict=strict),
        )
    paths = list(files)
    paths[index] = alias
    reads = watch_reads(monkeypatch)
    with pytest.raises(ConfigurationError, match="credential filename prohibited"):
        load_configuration(*paths)
    assert reads == [path.resolve() for path in files[:index]]


def test_reads_validated_target(files, monkeypatch):
    alias = files[0].with_name("alias.txt")
    target = files[0].resolve()
    resolve = Path.resolve
    monkeypatch.setattr(
        Path, "resolve",
        lambda path, strict=False: target if path == alias else resolve(path, strict=strict),
    )
    reads = watch_reads(monkeypatch)
    load_configuration(alias, files[1])
    assert reads == [target, files[1].resolve()]


def test_complete_limits_reject_execution_flag(files):
    for key in LIMITS:
        change(files, "risk_limits", key, 1)
    assert load_configuration(*files).policy.risk_limits.configured
    change(files, "", "order_execution_enabled", True)
    with pytest.raises(ConfigurationError, match="order_execution_enabled"):
        load_configuration(*files)
