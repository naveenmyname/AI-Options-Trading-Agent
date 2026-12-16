"""Session-only input for a declared paper account. No account verification."""

import getpass
import sys
from typing import Never
import warnings


class CredentialError(ValueError):
    """A credential was invalid or hidden input was unavailable."""


def _validated(value: object) -> str:
    if (
        type(value) is not str
        or not value
        or not value.isprintable()
        or any(char.isspace() for char in value)
    ):
        raise CredentialError("A credential is missing or contains invalid characters.")
    return value


class PaperCredentials:
    """Read-only values for explicit access in the current process.

    Redaction guards ordinary display only. The strings remain in process memory.
    """

    __slots__ = ("__api_key_id", "__secret_key")

    def __init__(self, api_key_id: str | None = None, secret_key: str | None = None) -> None:
        self.__api_key_id, self.__secret_key = _validated(api_key_id), _validated(secret_key)

    @property
    def api_key_id(self) -> str:
        return self.__api_key_id

    @property
    def secret_key(self) -> str:
        return self.__secret_key

    def __repr__(self) -> str:
        return "PaperCredentials(<redacted>)"

    def __format__(self, format_spec: str) -> str:
        return format(str(self), format_spec)

    def __getstate__(self) -> Never:
        raise TypeError("Credential serialization is disabled.")


def _read_hidden(prompt: str) -> str:
    try:
        if sys.stdin is not None and sys.stdin.isatty() is True:
            with warnings.catch_warnings():
                # Abort getpass before its fallback can read with echo enabled.
                warnings.simplefilter("error", getpass.GetPassWarning)
                return getpass.getpass(prompt)
    except (Exception, KeyboardInterrupt):
        # Terminal backends can include input in exceptions. Raise outside the
        # handler so the original exception is not chained to the public error.
        pass
    raise CredentialError("Could not obtain hidden input from an interactive terminal.")


def prompt_paper_credentials(*, confirm_paper_account: bool = False) -> PaperCredentials:
    """Prompt once per field after explicit owner confirmation.

    Confirmation declares intent only. No account or trading permissions are checked
    or changed. Both prompts require a terminal that supports hidden input.
    """
    if confirm_paper_account is not True:
        raise CredentialError("Explicit paper-account confirmation is required.")

    # Reject an invalid first entry before requesting the second.
    key_id = _validated(_read_hidden("Paper API key ID (hidden): "))
    secret = _read_hidden("Paper secret key (hidden): ")
    return PaperCredentials(key_id, secret)
