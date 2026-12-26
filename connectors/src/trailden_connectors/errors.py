"""Failures with a fixed code, safe to show and to paste.

A web error usually quotes the address it called (with dates and ids in it), the reply body (with
names, places and times) or a header (with the key). None of that may reach a report. So a
``ConnectorError`` holds only our own code, the HTTP status number and the class name of the cause.
"""

from __future__ import annotations

from enum import StrEnum


class ErrorCode(StrEnum):
    NO_KEY = "no_key"
    KEY_REJECTED = "key_rejected"  # the token request was refused: wrong or expired key
    TOKEN_REJECTED = "token_rejected"  # noqa: S105 (an error code) a data request was refused even with a fresh token
    FORBIDDEN = "forbidden"  # 403: the key lacks access, or the client is blocked
    NOT_FOUND = "not_found"
    RATE_LIMITED = "rate_limited"
    UNAVAILABLE = "service_unavailable"  # 5xx
    HTTP_ERROR = "http_error"  # any other status
    NETWORK = "network_error"  # no answer at all: DNS, TLS, timeout, refused
    BAD_TOKEN = "bad_token"  # noqa: S105 (an error code) the token reply wasn't a token we can use
    BAD_RESPONSE = "bad_response"  # the reply wasn't the JSON shape we expect
    RESPONSE_TOO_LARGE = "response_too_large"
    DOWNLOAD_NOT_A_FILE = "download_not_a_file"  # neither a ZIP nor a workout file
    DOWNLOAD_TOO_LARGE = "download_too_large"


class ConnectorError(Exception):
    def __init__(self, code: ErrorCode, *, stage: str, status: int | None = None,
                 cause: BaseException | None = None, retry_after: int | None = None) -> None:
        if not stage.isidentifier():
            raise TypeError("stage must be a fixed identifier from our own code")
        self.code = code
        self.stage = stage
        self.status = status if type(status) is int else None
        self.retry_after = retry_after if type(retry_after) is int else None  # seconds; not in the text
        self.cause_type = type(cause).__name__ if cause is not None else None
        super().__init__(self._text())

    def _text(self) -> str:
        parts = [f"{self.code.value} (stage {self.stage})"]
        if self.status is not None:
            parts.append(f"http status {self.status}")
        if self.cause_type:
            parts.append(f"cause {self.cause_type}")
        return "; ".join(parts)

    def report(self) -> dict[str, object]:
        return {"error": self.code.value, "stage": self.stage, "http_status": self.status,
                "cause_type": self.cause_type}


def status_error(status: int, *, stage: str, retry_after: int | None = None) -> ConnectorError:
    """The error for a refused HTTP request, by status number only."""
    if status == 401 and stage == "token":
        code = ErrorCode.KEY_REJECTED
    elif status == 401:
        code = ErrorCode.TOKEN_REJECTED
    elif status == 403:
        code = ErrorCode.FORBIDDEN
    elif status == 404:
        code = ErrorCode.NOT_FOUND
    elif status == 429:
        code = ErrorCode.RATE_LIMITED
    elif 500 <= status <= 599:
        code = ErrorCode.UNAVAILABLE
    else:
        code = ErrorCode.HTTP_ERROR
    return ConnectorError(code, stage=stage, status=status, retry_after=retry_after)
