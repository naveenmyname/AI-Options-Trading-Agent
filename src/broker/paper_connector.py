"""One explicitly authorized, read-only paper-account operation. No trading client."""

from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal, DecimalException
from enum import StrEnum, auto
import http.client
import json
import re
import socket
import ssl
from typing import Never

from ..configuration import Configuration
from ..risk.runtime_safety import SafetyDecision, SafetyReason, evaluate_order_execution
from .credentials import CredentialError, PaperCredentials


class BrokerErrorReason(StrEnum):
    """Stable public codes. No server or transport text is passed through."""

    NETWORK_NOT_AUTHORIZED = auto()
    INVALID_CONFIGURATION = auto()
    INVALID_CREDENTIALS = auto()
    AUTHENTICATION_FAILED = auto()
    FORBIDDEN = auto()
    RATE_LIMITED = auto()
    SERVICE_ERROR = auto()
    REDIRECT_REJECTED = auto()
    UNEXPECTED_STATUS = auto()
    DNS_FAILURE = auto()
    TLS_FAILURE = auto()
    TIMEOUT = auto()
    CONNECTION_FAILED = auto()
    INCOMPLETE_RESPONSE = auto()
    RESPONSE_TOO_LARGE = auto()
    INVALID_ENCODING = auto()
    INVALID_JSON = auto()
    INVALID_ACCOUNT = auto()


class BrokerConnectionError(Exception):
    """A sanitized failure of the paper-account operation."""

    def __init__(self, reason: BrokerErrorReason) -> None:
        self.reason = reason
        super().__init__(f"Paper account request failed ({reason.value}).")


# Non-deprecated AccountStatus values in the reviewed local Alpaca model.
_STATUSES = frozenset({
    "ACCOUNT_CLOSED", "ACCOUNT_CLOSED_PENDING", "ACCOUNT_UPDATED", "ACTION_REQUIRED",
    "ACTIVE", "APPROVAL_PENDING", "APPROVED", "INACTIVE", "LIMITED", "ONBOARDING",
    "PAPER_ONLY", "REJECTED", "SUBMISSION_FAILED", "SUBMITTED",
})
_MAX_BYTES = 256 * 1024
_TIMEOUT_SECONDS = 10


@dataclass(frozen=True, slots=True, repr=False)
class PaperAccountSnapshot:
    """Selected observations only. No status or balance grants permission to trade."""

    status: str
    currency: str
    cash: Decimal
    equity: Decimal
    buying_power: Decimal
    account_blocked: bool
    trading_blocked: bool
    options_buying_power: Decimal | None = None
    options_approved_level: int | None = None
    options_trading_level: int | None = None
    trade_suspended_by_user: bool | None = None

    def __post_init__(self) -> None:
        if type(self.status) is not str or self.status not in _STATUSES:
            raise BrokerConnectionError(BrokerErrorReason.INVALID_ACCOUNT)
        if type(self.currency) is not str or self.currency != "USD":
            raise BrokerConnectionError(BrokerErrorReason.INVALID_ACCOUNT)
        amounts: tuple[Decimal, ...] = (self.cash, self.equity, self.buying_power)
        if self.options_buying_power is not None:
            amounts += (self.options_buying_power,)
        for amount in amounts:
            if type(amount) is not Decimal or not amount.is_finite():
                raise BrokerConnectionError(BrokerErrorReason.INVALID_ACCOUNT)
        for level in (self.options_approved_level, self.options_trading_level):
            if level is not None and (type(level) is not int or not 0 <= level <= 3):
                raise BrokerConnectionError(BrokerErrorReason.INVALID_ACCOUNT)
        if type(self.account_blocked) is not bool or type(self.trading_blocked) is not bool:
            raise BrokerConnectionError(BrokerErrorReason.INVALID_ACCOUNT)
        if self.trade_suspended_by_user is not None and type(self.trade_suspended_by_user) is not bool:
            raise BrokerConnectionError(BrokerErrorReason.INVALID_ACCOUNT)


def _safe_development_policy(config: Configuration) -> bool:
    # NO_TRADE exercises the independent policy checks without proposing an entry.
    result = evaluate_order_execution(config, "SPY", "NO_TRADE")
    required = {
        SafetyReason.DEVELOPMENT_PHASE_LOCK,
        SafetyReason.ORDER_EXECUTION_DISABLED,
        SafetyReason.KILL_SWITCH_ACTIVE,
        SafetyReason.NO_TRADE_REQUESTED,
    }
    return (
        type(result) is SafetyDecision
        and result.allowed is False
        and type(result.reasons) is tuple
        and all(type(code) is SafetyReason for code in result.reasons)
        and set(result.reasons) in (required, required | {SafetyReason.UNDEFINED_RISK_LIMITS})
    )


def _checked_credentials(credentials: PaperCredentials) -> PaperCredentials:
    if type(credentials) is PaperCredentials:
        try:
            checked = PaperCredentials(credentials.api_key_id, credentials.secret_key)
            if checked.api_key_id.isascii() and checked.secret_key.isascii():
                return checked
        except (AttributeError, CredentialError):
            pass
    raise BrokerConnectionError(BrokerErrorReason.INVALID_CREDENTIALS)


def _verified_tls() -> ssl.SSLContext:
    # Build the client context directly. create_default_context can enable key
    # logging from SSLKEYLOGFILE before the caller gets the context.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.verify_flags |= ssl.VERIFY_X509_STRICT | ssl.VERIFY_X509_PARTIAL_CHAIN
    context.load_default_certs(ssl.Purpose.SERVER_AUTH)
    if (
        context.verify_mode != ssl.CERT_REQUIRED
        or context.check_hostname is not True
        or getattr(context, "keylog_filename", None) is not None
    ):
        raise BrokerConnectionError(BrokerErrorReason.TLS_FAILURE)
    return context


def _check_status(status: int) -> None:
    if type(status) is not int:
        raise BrokerConnectionError(BrokerErrorReason.UNEXPECTED_STATUS)
    if status == 200:
        return
    if 300 <= status < 400:
        raise BrokerConnectionError(BrokerErrorReason.REDIRECT_REJECTED)
    if 500 <= status < 600:
        raise BrokerConnectionError(BrokerErrorReason.SERVICE_ERROR)
    reasons = {
        401: BrokerErrorReason.AUTHENTICATION_FAILED,
        403: BrokerErrorReason.FORBIDDEN,
        429: BrokerErrorReason.RATE_LIMITED,
    }
    raise BrokerConnectionError(reasons.get(status, BrokerErrorReason.UNEXPECTED_STATUS))


# Limit framing separately so many tiny chunks or long trailers cannot cause
# unbounded reads even when the decoded account body is small.
_MAX_FRAMING_BYTES = 64 * 1024
_MAX_FRAMING_LINE = 8192
_TOKEN = rb"[!#$%&'*+\-.^_\x60|~0-9A-Za-z]+"
_QUOTED = rb'"(?:[\t\x20\x21\x23-\x5b\x5d-\x7e\x80-\xff]|\\[\t\x20-\x7e\x80-\xff])*"'
# A hexadecimal size and optional extensions with token or quoted values.
_CHUNK_LINE = re.compile(
    rb"([0-9a-fA-F]+)"
    rb"(?:[ \t]*;[ \t]*" + _TOKEN
    + rb"(?:[ \t]*=[ \t]*(?:" + _TOKEN + rb"|" + _QUOTED + rb"))?)*"
)
_TRAILER = re.compile(rb"(" + _TOKEN + rb"):[\t\x20-\x7e\x80-\xff]*")


def _read_chunked(response: http.client.HTTPResponse) -> bytes:
    """Consume only the chunk framing on CPython's buffered, unread body stream.

    HTTPResponse.read() would discard separators and tolerate EOF in trailers.
    The caller closes the response and connection even on a framing error.
    """
    stream = getattr(response, "fp", None)
    if stream is None or response.version != 11:
        raise BrokerConnectionError(BrokerErrorReason.INCOMPLETE_RESPONSE)

    remaining = _MAX_FRAMING_BYTES

    def read_line() -> bytes:
        nonlocal remaining
        limit = min(remaining, _MAX_FRAMING_LINE)
        line = stream.readline(limit + 1)
        if len(line) > limit:
            raise BrokerConnectionError(BrokerErrorReason.RESPONSE_TOO_LARGE)
        if not line.endswith(b"\r\n"):
            raise BrokerConnectionError(BrokerErrorReason.INCOMPLETE_RESPONSE)
        remaining -= len(line)
        return line[:-2]

    body = bytearray()
    while True:
        header = _CHUNK_LINE.fullmatch(read_line())
        if header is None:
            raise BrokerConnectionError(BrokerErrorReason.INCOMPLETE_RESPONSE)
        size = int(header[1], 16)
        if size == 0:
            break
        if size > _MAX_BYTES - len(body) or remaining < 2:
            raise BrokerConnectionError(BrokerErrorReason.RESPONSE_TOO_LARGE)
        data = stream.read(size)
        if len(data) != size or stream.read(2) != b"\r\n":
            raise BrokerConnectionError(BrokerErrorReason.INCOMPLETE_RESPONSE)
        remaining -= 2
        body.extend(data)

    # Only an explicit empty CRLF line terminates trailers. Ignore validated
    # trailer values and never let a trailer redefine the message framing.
    while line := read_line():
        field = _TRAILER.fullmatch(line)
        if field is None or field[1].lower() in (b"content-length", b"transfer-encoding"):
            raise BrokerConnectionError(BrokerErrorReason.INCOMPLETE_RESPONSE)
    return bytes(body)


def _read_body(response: http.client.HTTPResponse) -> bytes:
    """Accept fixed length, a single chunked coding, or bounded close delimiting.

    With neither framing header, EOF ends the body. An early close after an
    already complete JSON object cannot be distinguished from normal EOF.
    """
    _check_status(response.status)
    # A header parse defect can hide subsequent framing fields.
    headers = getattr(response, "headers", None)
    if isinstance(headers, http.client.HTTPMessage) and headers.defects:
        raise BrokerConnectionError(BrokerErrorReason.INCOMPLETE_RESPONSE)

    declared = response.getheader("Content-Length")
    transfer = response.getheader("Transfer-Encoding")
    if transfer is not None:
        # getheader joins repeated fields with commas. Accept precisely one
        # token, excluding duplicates, coding lists and even empty conflicts.
        if declared is not None or transfer.strip(" \t").lower() != "chunked":
            raise BrokerConnectionError(BrokerErrorReason.INCOMPLETE_RESPONSE)
        return _read_chunked(response)

    expected_length = None
    if declared is not None:
        if not re.fullmatch(r"[0-9]+", declared):
            raise BrokerConnectionError(BrokerErrorReason.INCOMPLETE_RESPONSE)
        digits = declared.lstrip("0") or "0"
        if len(digits) > len(str(_MAX_BYTES)):
            raise BrokerConnectionError(BrokerErrorReason.RESPONSE_TOO_LARGE)
        expected_length = int(digits)
        if expected_length > _MAX_BYTES:
            raise BrokerConnectionError(BrokerErrorReason.RESPONSE_TOO_LARGE)

    # A bounded read may return fewer bytes without raising IncompleteRead.
    body = response.read(_MAX_BYTES + 1)
    if len(body) > _MAX_BYTES:
        raise BrokerConnectionError(BrokerErrorReason.RESPONSE_TOO_LARGE)
    if expected_length is not None and len(body) != expected_length:
        raise BrokerConnectionError(BrokerErrorReason.INCOMPLETE_RESPONSE)
    return body


def _request_account(credentials: PaperCredentials) -> bytes:
    # Direct HTTPSConnection has no proxy discovery, redirect handler or retry loop.
    client = http.client.HTTPSConnection(
        "paper-api.alpaca.markets", 443, timeout=_TIMEOUT_SECONDS, context=_verified_tls()
    )
    with closing(client) as connection:
        connection.set_debuglevel(0)
        connection.request("GET", "/v2/account", body=None, headers={
            "APCA-API-KEY-ID": credentials.api_key_id,
            "APCA-API-SECRET-KEY": credentials.secret_key,
            "Accept": "application/json",
        })
        with closing(connection.getresponse()) as response:
            return _read_body(response)


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for name, value in pairs:
        if name in result:
            raise BrokerConnectionError(BrokerErrorReason.INVALID_JSON)
        result[name] = value
    return result


def _reject_constant(_: str) -> Never:
    raise BrokerConnectionError(BrokerErrorReason.INVALID_JSON)


def _amount(value: object) -> Decimal:
    # Alpaca supplies monetary amounts as decimal strings. Reject coercions,
    # including whitespace, underscores and non-ASCII digits accepted by Decimal.
    if type(value) is not str or not re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", value):
        raise BrokerConnectionError(BrokerErrorReason.INVALID_ACCOUNT)
    return Decimal(value)


def _snapshot(body: bytes) -> PaperAccountSnapshot:
    try:
        account = json.loads(
            body.decode("utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=_reject_constant,
            parse_float=Decimal,
        )
    except UnicodeDecodeError:
        raise BrokerConnectionError(BrokerErrorReason.INVALID_ENCODING) from None
    except (ValueError, DecimalException, RecursionError):
        raise BrokerConnectionError(BrokerErrorReason.INVALID_JSON) from None
    required = {
        "status", "currency", "cash", "equity", "buying_power", "account_blocked", "trading_blocked",
    }
    if type(account) is not dict or not required.issubset(account):
        raise BrokerConnectionError(BrokerErrorReason.INVALID_ACCOUNT)
    options_power = account.get("options_buying_power")
    return PaperAccountSnapshot(
        status=account["status"],
        currency=account["currency"],
        cash=_amount(account["cash"]),
        equity=_amount(account["equity"]),
        buying_power=_amount(account["buying_power"]),
        account_blocked=account["account_blocked"],
        trading_blocked=account["trading_blocked"],
        options_buying_power=None if options_power is None else _amount(options_power),
        options_approved_level=account.get("options_approved_level"),
        options_trading_level=account.get("options_trading_level"),
        trade_suspended_by_user=account.get("trade_suspended_by_user"),
    )


def fetch_paper_account(
    config: Configuration, credentials: PaperCredentials, *, authorize_network: bool = False
) -> PaperAccountSnapshot:
    """Read the paper account once. The 10-second socket timeout is per blocking
    operation, not a total request deadline. This never enables execution.
    """
    if authorize_network is not True:
        raise BrokerConnectionError(BrokerErrorReason.NETWORK_NOT_AUTHORIZED)
    try:
        if not _safe_development_policy(config):
            raise BrokerConnectionError(BrokerErrorReason.INVALID_CONFIGURATION)
        checked = _checked_credentials(credentials)
        body = _request_account(checked)
        return _snapshot(body)
    except BrokerConnectionError as error:
        reason = error.reason
    except socket.gaierror:
        reason = BrokerErrorReason.DNS_FAILURE
    except ssl.SSLError:
        reason = BrokerErrorReason.TLS_FAILURE
    except TimeoutError:
        reason = BrokerErrorReason.TIMEOUT
    except http.client.IncompleteRead:
        reason = BrokerErrorReason.INCOMPLETE_RESPONSE
    except Exception:
        # Never forward third-party messages, response bytes or headers.
        reason = BrokerErrorReason.CONNECTION_FAILED

    # Raise outside the handler to discard the original exception context.
    raise BrokerConnectionError(reason) from None
