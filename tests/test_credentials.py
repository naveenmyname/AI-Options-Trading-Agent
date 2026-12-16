"""Offline checks using synthetic strings and mocked terminal operations only."""

import builtins
import getpass
import importlib.util
import io
import json
import os
import pickle
import socket
import sys
import traceback
from unittest.mock import MagicMock, Mock
import warnings

import pytest

from src.configuration import load_configuration
from src.risk.runtime_safety import SafetyReason, evaluate_order_execution


_KEY = "synthetic-id-marker"
_SECRET = "synthetic-secret-marker"


def _forbidden(*args, **kwargs):
    pytest.fail("Unexpected input or external operation")


@pytest.fixture
def hidden(monkeypatch):
    # Install guards before importing the component, including on the first test.
    terminal = Mock(spec=["isatty", "readline"])
    terminal.isatty.return_value = True
    terminal.readline.side_effect = _forbidden
    monkeypatch.setattr(sys, "stdin", terminal)
    monkeypatch.setattr(builtins, "input", _forbidden)
    monkeypatch.setattr(getpass, "fallback_getpass", _forbidden)
    reader = Mock(side_effect=_forbidden)
    monkeypatch.setattr(getpass, "getpass", reader)
    return reader


@pytest.fixture
def credentials(hidden):
    from src.broker import credentials

    return credentials


def assert_redacted(text):
    assert _KEY not in text
    assert _SECRET not in text


@pytest.mark.parametrize(("key", "secret"), [
    (_KEY, _SECRET),
    ("a", "!"),
    ("A+/=-.42", "é漢字?@#"),
    ("X" * 512, "Y" * 1024),
])
def test_preserves_explicit_values(credentials, key, secret):
    pair = credentials.PaperCredentials(key, secret)
    assert pair.api_key_id == key
    assert pair.secret_key == secret


@pytest.mark.parametrize("missing", [{}, {"api_key_id": _KEY}, {"secret_key": _SECRET}])
def test_missing_argument(credentials, missing):
    with pytest.raises(credentials.CredentialError) as error:
        credentials.PaperCredentials(**missing)
    assert_redacted(str(error.value))


class StringSubclass(str):
    pass


@pytest.mark.parametrize("field", ["api_key_id", "secret_key"])
@pytest.mark.parametrize("bad", [
    None, "", " ", " \t ", " leading", "trailing ", "inside space",
    "a\nb", "a\rb", "a\tb", "a\0b", "a\x1bb", "a\x7fb", "a\x80b",
    "a\u00a0b", "a\u200bb", "a\u2028b", "a\ufeffb", "a\u202eb",
    0, 42, 1.5, False, True, b"bytes", [], {}, StringSubclass("text"),
    _KEY + " " + _SECRET,
])
def test_invalid_values_are_rejected_without_echo(credentials, field, bad):
    kwargs = {"api_key_id": _KEY, "secret_key": _SECRET}
    kwargs[field] = bad
    with pytest.raises(credentials.CredentialError) as error:
        credentials.PaperCredentials(**kwargs)
    assert_redacted(str(error.value))
    assert_redacted(repr(error.value))


def test_ordinary_display_is_redacted(credentials, capsys, caplog):
    pair = credentials.PaperCredentials(_KEY, _SECRET)
    for text in (str(pair), repr(pair), f"{pair}", f"{pair!r}", f"{pair:>40}",
                 "{}".format(pair), "%s" % pair, repr([pair])):
        assert_redacted(text)
        assert "redacted" in text.lower()
    assert capsys.readouterr() == ("", "")
    assert not caplog.records


@pytest.mark.parametrize("name", ["api_key_id", "secret_key"])
def test_read_only(credentials, name):
    pair = credentials.PaperCredentials(_KEY, _SECRET)
    with pytest.raises(AttributeError):
        setattr(pair, name, "replacement")
    with pytest.raises(AttributeError):
        delattr(pair, name)
    assert (pair.api_key_id, pair.secret_key) == (_KEY, _SECRET)


@pytest.mark.parametrize("export", [vars, dict, json.dumps, pickle.dumps, lambda p: p.__getstate__()])
def test_no_ordinary_export(credentials, export):
    pair = credentials.PaperCredentials(_KEY, _SECRET)
    with pytest.raises(TypeError) as error:
        export(pair)
    assert_redacted(str(error.value))


def test_confirmed_hidden_entry(credentials, hidden, capsys, caplog):
    hidden.side_effect = [_KEY, _SECRET]
    pair = credentials.prompt_paper_credentials(confirm_paper_account=True)
    assert (pair.api_key_id, pair.secret_key) == (_KEY, _SECRET)
    assert hidden.call_count == 2
    assert_redacted(repr(hidden.call_args_list))
    assert capsys.readouterr() == ("", "")
    assert not caplog.records


@pytest.mark.parametrize("kwargs", [
    {}, {"confirm_paper_account": False}, {"confirm_paper_account": None},
    {"confirm_paper_account": 1}, {"confirm_paper_account": "true"},
    {"confirm_paper_account": [_KEY]},
])
def test_explicit_true_required_before_terminal_access(credentials, hidden, kwargs):
    with pytest.raises(credentials.CredentialError) as error:
        credentials.prompt_paper_credentials(**kwargs)
    sys.stdin.isatty.assert_not_called()
    hidden.assert_not_called()
    assert_redacted(str(error.value))


@pytest.mark.parametrize("terminal", [None, io.StringIO(), object()])
def test_noninteractive_input(credentials, hidden, monkeypatch, terminal):
    monkeypatch.setattr(sys, "stdin", terminal)
    with pytest.raises(credentials.CredentialError):
        credentials.prompt_paper_credentials(confirm_paper_account=True)
    hidden.assert_not_called()


def test_failed_terminal_probe(credentials, hidden):
    sys.stdin.isatty.side_effect = OSError(_SECRET)
    with pytest.raises(credentials.CredentialError) as error:
        credentials.prompt_paper_credentials(confirm_paper_account=True)
    hidden.assert_not_called()
    assert_redacted(str(error.value))


@pytest.mark.parametrize("position", [1, 2])
@pytest.mark.parametrize("failure", [
    EOFError, KeyboardInterrupt, OSError, RuntimeError, ValueError, getpass.GetPassWarning,
])
def test_abort_without_retry_or_partial_result(credentials, hidden, position, failure, capsys, caplog):
    hidden.side_effect = [_KEY] * (position - 1) + [failure(_SECRET)]
    with pytest.raises(credentials.CredentialError) as error:
        credentials.prompt_paper_credentials(confirm_paper_account=True)
    assert hidden.call_count == position
    assert error.value.__context__ is None
    assert_redacted("".join(traceback.format_exception(error.value)))
    assert capsys.readouterr() == ("", "")
    assert not caplog.records


@pytest.mark.parametrize("position", [1, 2])
def test_echo_warning_aborts_before_fallback(credentials, hidden, position):
    def warn_before_echo(prompt):
        if position == 2 and hidden.call_count == 1:
            return _KEY
        warnings.warn(_SECRET, getpass.GetPassWarning)
        pytest.fail("Visible fallback reached")

    hidden.side_effect = warn_before_echo
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", getpass.GetPassWarning)
        filters = list(warnings.filters)
        with pytest.raises(credentials.CredentialError) as error:
            credentials.prompt_paper_credentials(confirm_paper_account=True)
        assert warnings.filters == filters
    assert hidden.call_count == position
    assert_redacted(str(error.value))


@pytest.mark.parametrize("position", [1, 2])
@pytest.mark.parametrize("bad", ["", None, _SECRET + "\n"])
def test_invalid_entry_stops_immediately(credentials, hidden, position, bad):
    hidden.side_effect = [_KEY] * (position - 1) + [bad]
    with pytest.raises(credentials.CredentialError) as error:
        credentials.prompt_paper_credentials(confirm_paper_account=True)
    assert hidden.call_count == position
    assert_redacted(str(error.value))


def test_import_and_prompt_are_isolated(hidden, monkeypatch):
    # Execute a fresh module without replacing the one used by other tests.
    spec = importlib.util.find_spec("src.broker.credentials")
    fresh = importlib.util.module_from_spec(spec)
    environment = MagicMock()
    with monkeypatch.context() as guard:
        guard.setattr(os, "environ", environment)
        guard.setattr(os, "getenv", _forbidden)
        guard.setattr(os, "putenv", _forbidden)
        guard.setattr(os, "open", _forbidden)
        guard.setattr(builtins, "open", _forbidden)
        guard.setattr(io, "open", _forbidden)
        guard.setattr(socket, "create_connection", _forbidden)
        guard.setattr(socket.socket, "connect", _forbidden)
        guard.setitem(sys.modules, "alpaca", None)
        spec.loader.exec_module(fresh)
        hidden.assert_not_called()
        sys.stdin.isatty.assert_not_called()
        hidden.side_effect = [_KEY, _SECRET]
        pair = fresh.prompt_paper_credentials(confirm_paper_account=True)
    assert not environment.mock_calls
    assert hidden.call_count == 2
    assert_redacted(repr(pair))
    assert all(value is not pair for value in vars(fresh).values())


def test_success_does_not_change_execution_permissions(credentials, hidden):
    config = load_configuration()
    before = evaluate_order_execution(config, "SPY", "BUY_CALL")
    hidden.side_effect = [_KEY, _SECRET]
    credentials.prompt_paper_credentials(confirm_paper_account=True)
    after = evaluate_order_execution(config, "SPY", "BUY_CALL")
    assert after == before
    assert after.allowed is False
    assert SafetyReason.DEVELOPMENT_PHASE_LOCK in after.reasons
    assert SafetyReason.ORDER_EXECUTION_DISABLED in after.reasons
    assert SafetyReason.KILL_SWITCH_ACTIVE in after.reasons
    assert SafetyReason.UNDEFINED_RISK_LIMITS in after.reasons
