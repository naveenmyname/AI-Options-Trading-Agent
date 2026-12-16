"""Offline paper-account contract tests. Never send an HTTP request."""

import builtins
from dataclasses import FrozenInstanceError, fields, replace
from decimal import Decimal
import getpass
import http.client
import importlib.util
import inspect
import io
import json
import os
import socket
import ssl
import sys
import traceback
from unittest.mock import Mock

import pytest

from src.broker import credentials
from src.configuration import Configuration, RiskLimits, load_configuration
from src.risk.runtime_safety import SafetyDecision, SafetyReason, evaluate_order_execution


_KEY = "synthetic-key+/="
_SECRET = "synthetic-secret!%&"
_PRIVATE = "synthetic-private-response"
_LIMIT = 256 * 1024


def _forbidden(*args, **kwargs):
    pytest.fail("Unexpected network, credential or persistence operation")


@pytest.fixture(autouse=True)
def transport(monkeypatch):
    # Install all guards before the connector is imported, including on a solo run.
    monkeypatch.setattr(socket, "getaddrinfo", _forbidden)
    monkeypatch.setattr(socket, "create_connection", _forbidden)
    monkeypatch.setattr(socket.socket, "connect", _forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", _forbidden)
    monkeypatch.setattr(http.client.HTTPConnection, "request", _forbidden)
    monkeypatch.setattr(getpass, "getpass", _forbidden)
    monkeypatch.setattr(builtins, "input", _forbidden)
    monkeypatch.setattr(credentials, "prompt_paper_credentials", _forbidden)
    monkeypatch.setitem(sys.modules, "alpaca", None)
    # Do not consult real trust stores or an environment-configured TLS key log.
    monkeypatch.setattr(ssl, "create_default_context", _forbidden)
    monkeypatch.setattr(ssl.SSLContext, "load_default_certs", Mock())
    factory = Mock()
    monkeypatch.setattr(http.client, "HTTPSConnection", factory)
    return factory


@pytest.fixture
def connector(transport):
    from src.broker import paper_connector

    return paper_connector


@pytest.fixture
def config():
    return load_configuration()


@pytest.fixture
def pair():
    return credentials.PaperCredentials(_KEY, _SECRET)


@pytest.fixture
def account():
    return {
        "status": "ACTIVE",
        "currency": "USD",
        "cash": "-1234.12345678901234567890123456789",
        "equity": "-0.01",
        "buying_power": "0",
        "options_buying_power": "5.50",
        "options_approved_level": 3,
        "options_trading_level": 2,
        "account_blocked": False,
        "trading_blocked": False,
        "trade_suspended_by_user": False,
        "account_number": _PRIVATE,
        "id": _PRIVATE,
        "irrelevant": {"marker": _PRIVATE},
    }


@pytest.fixture
def response(transport, account):
    result = transport.return_value.getresponse.return_value
    result.status = 200
    result.getheader.return_value = None
    result.read.return_value = json.dumps(account).encode()
    return result


def _fetch(connector, config, pair):
    return connector.fetch_paper_account(config, pair, authorize_network=True)


def _denied(connector, config, pair, reason, **kwargs):
    with pytest.raises(connector.BrokerConnectionError) as error:
        connector.fetch_paper_account(config, pair, **kwargs)
    assert error.value.reason is connector.BrokerErrorReason(reason)
    assert error.value.__cause__ is None
    assert error.value.__context__ is None
    rendered = repr(error.value) + "".join(traceback.format_exception(error.value))
    for marker in (_KEY, _SECRET, _PRIVATE, "APCA-API-KEY-ID", "APCA-API-SECRET-KEY"):
        assert marker not in rendered


def _failure(connector, config, pair, reason):
    _denied(connector, config, pair, reason, authorize_network=True)


def _policy(config, **changes):
    return replace(config, policy=replace(config.policy, **changes))


def test_import_and_public_surface(transport):
    spec = importlib.util.find_spec("src.broker.paper_connector")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    transport.assert_not_called()
    ssl.SSLContext.load_default_certs.assert_not_called()
    functions = {
        name for name, obj in vars(module).items()
        if inspect.isfunction(obj) and obj.__module__ == module.__name__ and not name.startswith("_")
    }
    assert functions == {"fetch_paper_account"}
    params = inspect.signature(module.fetch_paper_account).parameters
    assert tuple(params) == ("config", "credentials", "authorize_network")
    assert params["authorize_network"].default is False
    assert params["authorize_network"].kind is inspect.Parameter.KEYWORD_ONLY


@pytest.mark.parametrize("kwargs", [
    {}, {"authorize_network": False}, {"authorize_network": None},
    {"authorize_network": 1}, {"authorize_network": "true"}, {"authorize_network": [True]},
])
def test_not_authorized(connector, config, pair, transport, kwargs):
    _denied(connector, config, pair, "network_not_authorized", **kwargs)
    transport.assert_not_called()
    ssl.SSLContext.load_default_certs.assert_not_called()


@pytest.mark.parametrize("bad", [None, {}, True, object(), object.__new__(Configuration)])
def test_invalid_configuration(connector, pair, transport, bad):
    _failure(connector, bad, pair, "invalid_configuration")
    transport.assert_not_called()


@pytest.mark.parametrize(("section", "name", "value"), [
    ("broker", "base_url", "https://api.alpaca.markets"),
    ("broker", "base_url", "https://paper-api.alpaca.markets/"),
    ("broker", "base_url", _PRIVATE),
    ("application", "app_env", "production"),
    ("market_data", "stock_data_feed", "sip"),
    ("policy", "trading_mode", "live"),
    ("policy", "live_trading_enabled", True),
    ("policy", "live_trading_enabled", 0),
    ("policy", "order_execution_enabled", True),
    ("policy", "order_execution_enabled", "false"),
    ("policy", "allowed_underlyings", ("SPY", "QQQ", "IWM")),
    ("policy", "allowed_underlyings", ("SPY", "SPY")),
    ("policy", "allowed_decisions", ("BUY_CALL", "BUY_PUT", "SELL")),
    ("policy", "safety", None),
    ("policy", "restrictions", {}),
    ("policy", "risk_limits", None),
    ("risk_limits", "max_risk_per_trade_usd", float("nan")),
    ("risk_limits", "max_daily_loss_usd", -1),
    ("risk_limits", "max_open_positions", True),
    ("risk_limits", "max_contracts_per_trade", 1.5),
    ("safety", "kill_switch_active", 1),
    ("safety", "kill_switch_active", False),
    ("safety", "block_on_missing_data", False),
    ("safety", "block_on_stale_data", False),
    ("safety", "block_on_api_error", False),
    ("safety", "block_on_abnormal_spread", False),
    ("safety", "require_validated_model", False),
    ("restrictions", "allow_0dte", True),
    ("restrictions", "allow_short_options", True),
    ("restrictions", "allow_option_spreads", True),
    ("restrictions", "allow_margin", True),
    ("restrictions", "allow_model_to_modify_risk_limits", True),
    ("restrictions", "allow_automatic_live_promotion", True),
])
def test_unsafe_configuration(connector, config, pair, transport, section, name, value):
    nested = section in ("risk_limits", "restrictions", "safety")
    parent = config.policy if nested else config
    changed = replace(getattr(parent, section), **{name: value})
    bad = replace(parent, **{section: changed})
    _failure(connector, replace(config, policy=bad) if nested else bad, pair, "invalid_configuration")
    transport.assert_not_called()
    ssl.SSLContext.load_default_certs.assert_not_called()


@pytest.mark.parametrize("missing", [
    SafetyReason.ORDER_EXECUTION_DISABLED, SafetyReason.KILL_SWITCH_ACTIVE,
    SafetyReason.NO_TRADE_REQUESTED,
])
def test_denial_alone_is_insufficient(connector, config, pair, transport, monkeypatch, missing):
    normal = evaluate_order_execution(config, "SPY", "NO_TRADE")
    incomplete = SafetyDecision(tuple(r for r in normal.reasons if r != missing))
    monkeypatch.setattr(connector, "evaluate_order_execution", Mock(return_value=incomplete))
    _failure(connector, config, pair, "invalid_configuration")
    transport.assert_not_called()


@pytest.mark.parametrize("bad", [
    None, {}, _SECRET, object(), object.__new__(credentials.PaperCredentials),
])
def test_invalid_container(connector, config, transport, bad):
    _failure(connector, config, bad, "invalid_credentials")
    transport.assert_not_called()


@pytest.mark.parametrize("name", ["api_key_id", "secret_key"])
@pytest.mark.parametrize("value", [
    "", " ", "a b", _SECRET + "\r\ninjected", "\x00", "\x7f", "é", "漢", None, True, b"x",
])
def test_revalidate_before_transport(connector, config, pair, transport, name, value):
    object.__setattr__(pair, "_PaperCredentials__" + name, value)
    _failure(connector, config, pair, "invalid_credentials")
    transport.assert_not_called()
    ssl.SSLContext.load_default_certs.assert_not_called()


def test_fixed_operation_and_tls(connector, config, pair, transport, response):
    assert not config.policy.risk_limits.configured
    before = evaluate_order_execution(config, "SPY", "BUY_CALL")
    _fetch(connector, config, pair)
    transport.assert_called_once()
    args, kwargs = transport.call_args
    assert args == ("paper-api.alpaca.markets", 443)
    assert kwargs["timeout"] == 10
    ctx = kwargs["context"]
    assert ctx.protocol == ssl.PROTOCOL_TLS_CLIENT
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.check_hostname is True
    assert getattr(ctx, "keylog_filename", None) is None
    ssl.SSLContext.load_default_certs.assert_called_once_with(ssl.Purpose.SERVER_AUTH)
    connection = transport.return_value
    connection.set_debuglevel.assert_called_once_with(0)
    connection.set_tunnel.assert_not_called()
    connection.request.assert_called_once_with("GET", "/v2/account", body=None, headers={
        "APCA-API-KEY-ID": _KEY,
        "APCA-API-SECRET-KEY": _SECRET,
        "Accept": "application/json",
    })
    connection.getresponse.assert_called_once_with()
    response.read.assert_called_once_with(_LIMIT + 1)
    response.close.assert_called_once_with()
    connection.close.assert_called_once_with()
    assert evaluate_order_execution(config, "SPY", "BUY_CALL") == before
    assert before.allowed is False
    assert SafetyReason.DEVELOPMENT_PHASE_LOCK in before.reasons


@pytest.mark.parametrize("limits", [RiskLimits(1, None, 1, None), RiskLimits(1, 2, 1, 1)])
def test_limits_do_not_grant_execution(connector, config, pair, response, limits):
    changed = _policy(config, risk_limits=limits)
    assert _fetch(connector, changed, pair).status == "ACTIVE"
    assert evaluate_order_execution(changed, "QQQ", "BUY_PUT").allowed is False


def test_no_discovery_persistence_or_output(connector, config, pair, response, monkeypatch, capsys, caplog):
    with monkeypatch.context() as guard:
        guard.setattr(os, "getenv", _forbidden)
        guard.setattr(os, "putenv", _forbidden)
        guard.setattr(os, "open", _forbidden)
        guard.setattr(builtins, "open", _forbidden)
        guard.setattr(io, "open", _forbidden)
        snapshot = _fetch(connector, config, pair)
    assert capsys.readouterr() == ("", "")
    assert not caplog.records
    for marker in (_KEY, _SECRET, _PRIVATE, "account_number", "APCA-API"):
        assert marker not in repr(snapshot)
        assert marker not in repr(vars(connector))
    assert not hasattr(snapshot, "__dict__")
    assert not any(obj is pair or obj is snapshot for obj in vars(connector).values())


def test_snapshot_projection_and_exact_decimals(connector, config, pair, account, response):
    result = _fetch(connector, config, pair)
    assert isinstance(result, connector.PaperAccountSnapshot)
    assert {f.name for f in fields(result)} == set(account) - {"account_number", "id", "irrelevant"}
    assert result.status == "ACTIVE"
    assert result.currency == "USD"
    assert result.cash == Decimal("-1234.12345678901234567890123456789")
    assert result.equity == Decimal("-0.01")
    assert result.buying_power == Decimal("0")
    assert result.options_buying_power == Decimal("5.50")
    assert result.options_approved_level == 3
    assert result.options_trading_level == 2
    assert result.account_blocked is result.trading_blocked is result.trade_suspended_by_user is False
    with pytest.raises(FrozenInstanceError):
        result.status = "LIMITED"


@pytest.mark.parametrize("absent", [True, False])
def test_unavailable_is_not_zero_or_false(connector, config, pair, account, response, absent):
    optional = ("options_buying_power", "options_approved_level", "options_trading_level",
                "trade_suspended_by_user")
    for key in optional:
        if absent:
            del account[key]
        else:
            account[key] = None
    response.read.return_value = json.dumps(account).encode()
    snapshot = _fetch(connector, config, pair)
    assert all(getattr(snapshot, name) is None for name in optional)
    assert snapshot.buying_power == Decimal(0)
    assert snapshot.account_blocked is False


@pytest.mark.parametrize("level", range(4))
def test_options_levels_and_missing_approval(connector, config, pair, account, response, level):
    del account["options_approved_level"]
    account["options_trading_level"] = level
    account["options_buying_power"] = "0.00"
    response.read.return_value = json.dumps(account).encode()
    snapshot = _fetch(connector, config, pair)
    assert snapshot.options_approved_level is None
    assert snapshot.options_trading_level == level
    assert snapshot.options_buying_power == Decimal(0)


@pytest.mark.parametrize(("key", "value"), [
    ("status", "ONBOARDING"), ("status", "LIMITED"), ("status", "ACCOUNT_CLOSED"),
    ("status", "REJECTED"), ("status", "INACTIVE"), ("account_blocked", True),
    ("trading_blocked", True), ("trade_suspended_by_user", True),
])
def test_restricted_accounts_are_observations_only(connector, config, pair, account, response, key, value):
    account[key] = value
    response.read.return_value = json.dumps(account).encode()
    result = _fetch(connector, config, pair)
    assert getattr(result, key) == value
    assert not getattr(result, "ready_for_trading", False)
    assert not evaluate_order_execution(config, "SPY", "BUY_CALL").allowed


@pytest.mark.parametrize("key", [
    "status", "currency", "cash", "equity", "buying_power", "account_blocked", "trading_blocked",
])
def test_missing_core_fields(connector, config, pair, account, response, key):
    del account[key]
    response.read.return_value = json.dumps(account).encode()
    _failure(connector, config, pair, "invalid_account")


@pytest.mark.parametrize(("key", "value"), [
    ("status", "active"), ("status", _PRIVATE), ("status", []), ("status", None),
    ("currency", "usd"), ("currency", None), ("currency", _PRIVATE),
    ("cash", None), ("equity", None), ("buying_power", None),
    ("account_blocked", 0), ("account_blocked", None),
    ("trading_blocked", "false"), ("trading_blocked", 1),
    ("trade_suspended_by_user", 1), ("trade_suspended_by_user", "true"),
])
def test_invalid_account_fields(connector, config, pair, account, response, key, value):
    account[key] = value
    response.read.return_value = json.dumps(account).encode()
    _failure(connector, config, pair, "invalid_account")


@pytest.mark.parametrize("key", ["cash", "equity", "buying_power", "options_buying_power"])
@pytest.mark.parametrize("bad", ["NaN", "-Infinity", "Infinity", " ", "1_2", " 1", True, 1, 1.5, []])
def test_bad_amounts(connector, config, pair, account, response, key, bad):
    account[key] = bad
    response.read.return_value = json.dumps(account).encode()
    _failure(connector, config, pair, "invalid_account")


@pytest.mark.parametrize("key", ["options_approved_level", "options_trading_level"])
@pytest.mark.parametrize("bad", [-1, 4, True, False, 1.0, 1.5, "2", {}])
def test_bad_levels(connector, config, pair, account, response, key, bad):
    account[key] = bad
    response.read.return_value = json.dumps(account).encode()
    _failure(connector, config, pair, "invalid_account")


@pytest.mark.parametrize(("key", "value"), [
    ("cash", 0), ("equity", Decimal("NaN")), ("buying_power", Decimal("Infinity")),
    ("options_buying_power", Decimal("-Infinity")), ("options_trading_level", True),
    ("account_blocked", 0), ("status", _PRIVATE),
])
def test_direct_snapshot_validation(connector, config, pair, response, key, value):
    snapshot = _fetch(connector, config, pair)
    with pytest.raises(connector.BrokerConnectionError) as error:
        replace(snapshot, **{key: value})
    assert error.value.reason is connector.BrokerErrorReason.INVALID_ACCOUNT
    assert _PRIVATE not in str(error.value)


@pytest.mark.parametrize(("body", "reason"), [
    (b"\xff", "invalid_encoding"),
    (b"", "invalid_json"),
    (b"{", "invalid_json"),
    (b"[]", "invalid_account"),
    (b"null", "invalid_account"),
    (b'{"status":"ACTIVE","status":"ACTIVE"}', "invalid_json"),
    (b'{"ignored":{"a":1,"a":2}}', "invalid_json"),
    (b'{"cash":NaN}', "invalid_json"),
    (b'{"cash":Infinity}', "invalid_json"),
    (b"[" * 32 + b"]" * 32, "invalid_account"),
    (b"[" * 2000 + b"!" + b"]" * 2000, "invalid_json"),
    (_PRIVATE.encode(), "invalid_json"),
])
def test_invalid_body(connector, config, pair, transport, response, body, reason):
    response.read.return_value = body
    _failure(connector, config, pair, reason)
    response.close.assert_called_once_with()
    transport.return_value.close.assert_called_once_with()


@pytest.mark.parametrize(("status", "reason"), [
    (401, "authentication_failed"), (403, "forbidden"), (429, "rate_limited"),
    (500, "service_error"), (503, "service_error"), (599, "service_error"),
    (301, "redirect_rejected"), (302, "redirect_rejected"), (307, "redirect_rejected"),
    (308, "redirect_rejected"), (201, "unexpected_status"), (204, "unexpected_status"),
    (404, "unexpected_status"), (True, "unexpected_status"),
])
def test_http_failures_never_read_retry_or_redirect(connector, config, pair, transport, response, status, reason):
    response.status = status
    response.read.return_value = _PRIVATE.encode()
    response.getheader.return_value = "https://api.alpaca.markets"
    _failure(connector, config, pair, reason)
    transport.assert_called_once()
    transport.return_value.request.assert_called_once()
    response.read.assert_not_called()
    response.close.assert_called_once_with()
    transport.return_value.close.assert_called_once_with()


@pytest.mark.parametrize(("where", "exception", "reason"), [
    ("constructor", OSError, "connection_failed"),
    ("request", socket.gaierror, "dns_failure"),
    ("request", ConnectionRefusedError, "connection_failed"),
    ("request", ssl.SSLCertVerificationError, "tls_failure"),
    ("request", ssl.SSLError, "tls_failure"),
    ("request", TimeoutError, "timeout"),
    ("request", RuntimeError, "connection_failed"),
    ("request", ValueError, "connection_failed"),
    ("getresponse", KeyError, "connection_failed"),
    ("getresponse", http.client.RemoteDisconnected, "connection_failed"),
    ("read", TimeoutError, "timeout"),
    ("read", http.client.IncompleteRead, "incomplete_response"),
    ("close", OSError, "connection_failed"),
])
def test_transport_failures(
    connector, config, pair, transport, response, where, exception, reason, capsys, caplog,
):
    connection = transport.return_value
    operation = {
        "constructor": transport, "request": connection.request, "getresponse": connection.getresponse,
        "read": response.read, "close": connection.close,
    }[where]
    message = f"APCA-API-KEY-ID {_KEY} APCA-API-SECRET-KEY {_SECRET} {_PRIVATE}"
    operation.side_effect = exception(message.encode() if exception is http.client.IncompleteRead else message)
    _failure(connector, config, pair, reason)
    transport.assert_called_once()
    assert connection.request.call_count <= 1
    if where != "constructor":
        connection.close.assert_called_once_with()
    if where == "read":
        response.close.assert_called_once_with()
    assert capsys.readouterr() == ("", "")
    assert not caplog.records


@pytest.mark.parametrize(("field", "bad"), [
    ("verify_mode", ssl.CERT_NONE), ("check_hostname", False), ("keylog_filename", _PRIVATE),
])
def test_unsafe_tls_rejected_before_connect(connector, config, pair, transport, monkeypatch, field, bad):
    context = Mock(verify_flags=0, verify_mode=ssl.CERT_REQUIRED, check_hostname=True, keylog_filename=None)
    setattr(context, field, bad)
    monkeypatch.setattr(ssl, "SSLContext", Mock(return_value=context))
    _failure(connector, config, pair, "tls_failure")
    transport.assert_not_called()


@pytest.mark.parametrize("declared", [str(_LIMIT + 1), "9" * 5000])
def test_excessive_length_rejected_before_read(connector, config, pair, response, declared):
    response.getheader.side_effect = {"Content-Length": declared}.get
    _failure(connector, config, pair, "response_too_large")
    response.read.assert_not_called()


def test_body_limit_without_header(connector, config, pair, response):
    response.read.return_value = response.read.return_value.ljust(_LIMIT + 1, b" ")
    _failure(connector, config, pair, "response_too_large")
    response.read.assert_called_once_with(_LIMIT + 1)


def test_exact_body_limit(connector, config, pair, response):
    response.getheader.side_effect = {"Content-Length": str(_LIMIT)}.get
    response.read.return_value = response.read.return_value.ljust(_LIMIT, b" ")
    assert _fetch(connector, config, pair).status == "ACTIVE"


@pytest.mark.parametrize("length", ["-1", "1, 1", "invalid", "0", "9999"])
def test_bad_or_mismatched_length(connector, config, pair, response, length):
    response.getheader.side_effect = {"Content-Length": length}.get
    _failure(connector, config, pair, "incomplete_response")


def test_conflicting_framing(connector, config, pair, response):
    response.getheader.side_effect = {"Content-Length": "5", "Transfer-Encoding": "chunked"}.get
    _failure(connector, config, pair, "incomplete_response")
    response.read.assert_not_called()


def test_parser_recursion_failure(connector, config, pair, response, monkeypatch):
    monkeypatch.setattr(json, "loads", Mock(side_effect=RecursionError(_PRIVATE)))
    _failure(connector, config, pair, "invalid_json")


def test_truncated_valid_json_on_simulated_stream(connector, config, pair, transport, account):
    # Exercise the stdlib's bounded read behavior entirely in memory.
    body = json.dumps(account).encode()
    wire = b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % (len(body) + 1) + body
    sock = Mock()
    sock.makefile.return_value = io.BytesIO(wire)
    reply = http.client.HTTPResponse(sock)
    reply.begin()
    transport.return_value.getresponse.return_value = reply
    _failure(connector, config, pair, "incomplete_response")
    assert reply.isclosed()
    transport.return_value.close.assert_called_once_with()


_CHUNKED = b"Transfer-Encoding: chunked"


def _wire_response(transport, headers, payload):
    """Parse actual wire bytes with the standard library, without a socket."""
    stream = io.BytesIO(b"\r\n".join((b"HTTP/1.1 200 OK", *headers, b"", payload)))
    sock = Mock()
    sock.makefile.return_value = stream
    reply = http.client.HTTPResponse(sock)
    reply.begin()
    transport.return_value.getresponse.return_value = reply
    return reply, stream


def _chunk(data):
    return b"%X\r\n" % len(data) + data + b"\r\n"


@pytest.fixture
def wire_failure(connector, config, pair, transport, capsys, caplog):
    def check(headers, payload, reason="incomplete_response"):
        reply, stream = _wire_response(transport, headers, payload)
        _failure(connector, config, pair, reason)
        assert reply.isclosed() and stream.closed
        transport.return_value.close.assert_called_once_with()
        assert capsys.readouterr() == ("", "")
        assert not caplog.records

    return check


@pytest.mark.parametrize("framing", [
    "length", "chunked", "trailers", "extensions", "close", "exact_limit",
])
def test_valid_wire_framing(connector, config, pair, transport, account, framing):
    data = json.dumps(account).encode()
    if framing == "length":
        headers = (b"Content-Length: %d" % len(data),)
        payload = data
    elif framing == "close":
        headers = (b"Connection: close",)
        payload = data
    else:
        headers = (b"Transfer-Encoding: ChUnKeD",)
        if framing == "exact_limit":
            data = data.ljust(_LIMIT, b" ")
        chunks = _chunk(data[:13]) + _chunk(data[13:])
        if framing == "trailers":
            headers += (b"Trailer: X-Info, X-Trace",)
            payload = chunks + b"0\r\nX-Info: synthetic-private-response\r\nX-Trace: ok\r\n\r\n"
        elif framing == "extensions":
            chunks = chunks.replace(b"D\r\n", b'D;flag;tag="a;b"\r\n', 1)
            payload = chunks + b"00;end=yes\r\n\r\n"
        else:
            payload = chunks + b"0\r\n\r\n"

    reply, stream = _wire_response(transport, headers, payload)
    result = _fetch(connector, config, pair)
    assert result.status == account["status"]
    assert result.cash == Decimal(account["cash"])
    assert reply.isclosed() and stream.closed
    transport.return_value.close.assert_called_once_with()


@pytest.mark.parametrize("ending", [
    pytest.param(b"\r\n0\r\n", id="missing-final-crlf"),
    pytest.param(b"\r\n0\r\nX-Info: synthetic-private-response\r\n", id="unterminated-trailer"),
    pytest.param(b"XX0\r\n\r\n", id="invalid-data-separator"),
])
def test_reviewed_chunk_failures(wire_failure, account, ending):
    data = json.dumps(account).encode()
    wire_failure((_CHUNKED,), b"%x\r\n" % len(data) + data + ending)


@pytest.mark.parametrize(("headers", "chunked_body"), [
    pytest.param((b"Transfer-Encoding: gzip",), False, id="gzip"),
    pytest.param((b"Transfer-Encoding: gzip, chunked",), False, id="coding-list"),
    pytest.param((_CHUNKED, b"Transfer-Encoding: gzip"), True, id="conflicting-codings"),
])
def test_reviewed_coding_failures(wire_failure, account, headers, chunked_body):
    data = json.dumps(account).encode()
    payload = _chunk(data) + b"0\r\n\r\n" if chunked_body else data
    wire_failure(headers, payload)


@pytest.mark.parametrize("headers", [
    (_CHUNKED, _CHUNKED),
    (b"Transfer-Encoding: chunked, chunked",),
    (b"Transfer-Encoding: gzip", _CHUNKED),
    (b"Transfer-Encoding:",),
    (b"Transfer-Encoding: identity",),
    (b"Transfer-Encoding: chunked;name=value",),
    (b"Transfer-Encoding : gzip",),
])
def test_ambiguous_or_unsupported_codings(wire_failure, account, headers):
    data = json.dumps(account).encode()
    payload = _chunk(data) + b"0\r\n\r\n" if headers[0] == _CHUNKED else data
    wire_failure(headers, payload)


@pytest.mark.parametrize("other", [(_CHUNKED,), (b"Transfer-Encoding:",), (b"Transfer-Encoding: gzip",)])
def test_wire_conflicting_length(wire_failure, account, other):
    data = json.dumps(account).encode()
    payload = _chunk(data) + b"0\r\n\r\n" if other == (_CHUNKED,) else data
    wire_failure((b"Content-Length: %d" % len(data), *other), payload)


@pytest.mark.parametrize("ending", [
    b"", b"0", b"0\n\r\n", b"0\r\n\n", b"0\r\nX-Info: partial",
    b"0\r\nno-colon\r\n\r\n", b"0\r\nContent-Length: 0\r\n\r\n",
    b"0\r\nTransfer-Encoding: chunked\r\n\r\n", b"0\r\nX-Info: bad\x00value\r\n\r\n",
    b"+0\r\n\r\n", b"0x0\r\n\r\n", b"0;missing=\r\n\r\n", b'0;tag="open\r\n\r\n',
])
def test_invalid_chunk_termination(wire_failure, account, ending):
    wire_failure((_CHUNKED,), _chunk(json.dumps(account).encode()) + ending)


@pytest.mark.parametrize("size_line", [b"%x\n", b"+%x\r\n", b"0x%x\r\n", b"%x;\r\n"])
def test_malformed_size_line(wire_failure, account, size_line):
    data = json.dumps(account).encode()
    wire_failure((_CHUNKED,), size_line % len(data) + data + b"\r\n0\r\n\r\n")


def test_short_data_chunk(wire_failure, account):
    data = json.dumps(account).encode()
    wire_failure((_CHUNKED,), b"%x\r\n" % (len(data) + 1) + data)


def test_truncated_length_on_wire(wire_failure, account):
    data = json.dumps(account).encode()
    wire_failure((b"Content-Length: %d" % (len(data) + 1),), data)


def test_chunk_size_exceeds_limit_before_payload(wire_failure):
    wire_failure((_CHUNKED,), b"%x\r\n" % (_LIMIT + 1), "response_too_large")


def test_cumulative_chunk_limit(wire_failure, account):
    data = json.dumps(account).encode().ljust(_LIMIT, b" ")
    wire_failure((_CHUNKED,), _chunk(data) + _chunk(b" ") + b"0\r\n\r\n", "response_too_large")


def test_oversized_trailer_line(wire_failure, account):
    data = _chunk(json.dumps(account).encode())
    wire_failure((_CHUNKED,), data + b"0\r\nX: " + b"a" * 8192 + b"\r\n\r\n", "response_too_large")


def test_cumulative_metadata_limit(wire_failure, account):
    data = _chunk(json.dumps(account).encode())
    trailers = (b"X: " + b"a" * 1024 + b"\r\n") * 64
    wire_failure((_CHUNKED,), data + b"0\r\n" + trailers + b"\r\n", "response_too_large")
