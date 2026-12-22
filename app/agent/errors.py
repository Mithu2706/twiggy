"""What went wrong when the language model call failed, in terms the rest of the agent can act on.

`classify_llm_error` turns an HTTP status, a provider message or an exception into one of a
few classes. The retry policy (llm.py) and the messages shown to the customer (genie.py) both
work from the class, never from the raw provider text.
"""

import re
from enum import Enum

import httpx


class ErrorClass(str, Enum):
    RATE_LIMITED = "RATE_LIMITED"  # 429: too many requests or quota used up
    OVERLOADED = "OVERLOADED"  # the provider is busy or failing on its side (503, "high demand")
    AUTH = "AUTH"  # 401/403: the key is missing, wrong or not allowed
    MODEL_NOT_FOUND = "MODEL_NOT_FOUND"  # 404: the model name is wrong or has been retired
    BAD_REQUEST = "BAD_REQUEST"  # 400: the provider rejected what we sent
    TIMEOUT = "TIMEOUT"  # no answer in time
    UNKNOWN = "UNKNOWN"


# Waiting and asking again can help for these. For the others it cannot: a wrong key or a
# retired model stays wrong.
RETRYABLE = {ErrorClass.RATE_LIMITED, ErrorClass.OVERLOADED, ErrorClass.TIMEOUT}

_BY_STATUS = {
    408: ErrorClass.TIMEOUT,
    429: ErrorClass.RATE_LIMITED,
    401: ErrorClass.AUTH,
    403: ErrorClass.AUTH,
    404: ErrorClass.MODEL_NOT_FOUND,
    500: ErrorClass.OVERLOADED,  # providers document these as "wait and retry"
    502: ErrorClass.OVERLOADED,
    503: ErrorClass.OVERLOADED,
    504: ErrorClass.OVERLOADED,
}

# Used only when the status does not decide it (a 400, or no status at all). Some providers
# answer an unknown model with 400, or overload with a message and an odd status.
_BY_TEXT = [
    (re.compile(r"model.{0,40}not.{0,10}(found|exist|available|supported)|no longer available", re.I), ErrorClass.MODEL_NOT_FOUND),
    (re.compile(r"high demand|overloaded|try again later|unavailable", re.I), ErrorClass.OVERLOADED),
    (re.compile(r"rate.?limit|quota|too many requests|resource.?exhausted", re.I), ErrorClass.RATE_LIMITED),
    (re.compile(r"api key|permission denied|unauthori[sz]ed|invalid.{0,20}credentials", re.I), ErrorClass.AUTH),
]


def classify_llm_error(exc_or_status: object, message: str = "") -> ErrorClass:
    """Classify an HTTP status code (int) or an exception.

    Understands an `LLMError`, an httpx timeout or status error, a built-in TimeoutError, and
    any exception with a `status_code` (or `status`) attribute. `message` is the provider's
    own text, used only when the status does not decide the class.
    """
    status: int | None = None
    if isinstance(exc_or_status, int):
        status = exc_or_status
    elif isinstance(exc_or_status, (httpx.TimeoutException, TimeoutError)) or getattr(exc_or_status, "timed_out", False):
        return ErrorClass.TIMEOUT
    elif exc_or_status is not None:
        status = _status_of(exc_or_status)
        message = message or getattr(exc_or_status, "provider_message", "")

    if status in _BY_STATUS:
        return _BY_STATUS[status]
    for pattern, kind in _BY_TEXT:
        if message and pattern.search(message):
            return kind
    if status == 400:
        return ErrorClass.BAD_REQUEST
    return ErrorClass.UNKNOWN


def _status_of(exc: object) -> int | None:
    for name in ("status", "status_code"):
        value = getattr(exc, name, None)
        if isinstance(value, int):
            return value
    response = getattr(exc, "response", None)  # httpx.HTTPStatusError
    value = getattr(response, "status_code", None)
    return value if isinstance(value, int) else None


# ---------- keeping the API key out of logs and messages ----------

_KEY_SHAPES = [
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),  # Google
    re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"\bgsk_[A-Za-z0-9]{16,}"),  # Groq
    re.compile(r"Bearer\s+[A-Za-z0-9._~+/\-]{12,}", re.I),
    re.compile(r"([?&]key=)[^&\s\"']+", re.I),
]


def redact(text: str, *secrets: str | None) -> str:
    """Remove the API key (given exactly, or recognisable by its shape) from provider text."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[redacted]")
    for shape in _KEY_SHAPES:
        text = shape.sub(lambda m: (m.group(1) if m.groups() else "") + "[redacted]", text)
    return text


# ---------- what the customer is told ----------

# One fixed sentence per class. Provider text is never shown to the customer: it is logged
# instead, so it cannot leak a key or confuse someone who only wanted dinner.
FAILURE_MESSAGES = {
    ErrorClass.RATE_LIMITED: "The AI service is rate-limited right now. Wait a minute and send again.",
    ErrorClass.OVERLOADED: "The AI model is busy right now. Try again in a minute, or ask the admin to switch models.",
    ErrorClass.AUTH: "The AI service key is not accepted. The site owner needs to check the server configuration.",
    ErrorClass.MODEL_NOT_FOUND: "The configured AI model is not available. The site owner needs to change the model setting.",
    ErrorClass.BAD_REQUEST: (
        "The AI service rejected this request. Try starting a new chat; if it keeps happening, "
        "the site owner can find the reason in the server log."
    ),
    ErrorClass.TIMEOUT: "The AI service did not answer in time. Try again in a minute.",
    ErrorClass.UNKNOWN: "Something went wrong with the AI service.",
}


def failure_message(kind: ErrorClass) -> str:
    return FAILURE_MESSAGES[kind]
