"""Settings read from the environment (and from .env, if present)."""

import os

from dotenv import load_dotenv

load_dotenv()

# An order above this many rupees needs a second, explicit confirmation of the amount.
BUDGET_CONFIRM_THRESHOLD = 2000


def db_path() -> str:
    return os.getenv("DB_PATH") or "./twiggy.db"


def dataset_dir() -> str | None:
    return os.getenv("DATASET_DIR")


def token_secret() -> str:
    return os.getenv("TOKEN_SECRET", "")


def app_env() -> str:
    return os.getenv("APP_ENV", "development")


def is_production() -> bool:
    return app_env().strip().lower() == "production"


PLACEHOLDER_SECRETS = {"", "change-me"}


def check_production_settings() -> None:
    """Refuse to start in production with the placeholder secret from .env.example."""
    if is_production() and token_secret().strip() in PLACEHOLDER_SECRETS:
        raise RuntimeError(
            "Refusing to start: APP_ENV=production but TOKEN_SECRET is missing or still 'change-me'. "
            "Set it to a long random value, for example: python -c \"import secrets; print(secrets.token_hex(32))\""
        )


def allowed_hosts() -> list[str]:
    """Public host names this server answers to. The MCP endpoint rejects any other Host header.

    Set ALLOWED_HOSTS (comma separated) yourself, or rely on the variables Render, Railway and
    Fly set for you.
    """
    names = os.getenv("ALLOWED_HOSTS", "").split(",")
    names += [os.getenv("RENDER_EXTERNAL_HOSTNAME", ""), os.getenv("RAILWAY_PUBLIC_DOMAIN", "")]
    if os.getenv("FLY_APP_NAME"):
        names.append(f"{os.environ['FLY_APP_NAME']}.fly.dev")
    return [name.strip() for name in names if name.strip()]


# The language model behind the Genie: any OpenAI-compatible chat endpoint with tool calling.
def llm_base_url() -> str | None:
    return os.getenv("LLM_BASE_URL") or None


def llm_api_key() -> str | None:
    return os.getenv("LLM_API_KEY") or None


def llm_model() -> str | None:
    return os.getenv("LLM_MODEL") or None


def llm_fallback_models() -> list[str]:
    """Other models on the same provider and key, tried in order if the main one stays overloaded.
    LLM_FALLBACK_MODELS is comma separated; empty (the default) means no fallback."""
    names: list[str] = []
    for name in os.getenv("LLM_FALLBACK_MODELS", "").split(","):
        name = name.strip()
        if name and name != llm_model() and name not in names:
            names.append(name)
    return names


DEFAULT_LLM_TIMEOUT = 25.0


def llm_timeout() -> float:
    """Seconds to wait for one model answer before asking again. Normal answers take 1 to 10.
    A call that is still silent after this is a stall, so a short wait plus a retry beats a long wait."""
    try:
        value = float(os.getenv("LLM_TIMEOUT_SECONDS", ""))
    except ValueError:
        return DEFAULT_LLM_TIMEOUT
    return value if value > 0 else DEFAULT_LLM_TIMEOUT
