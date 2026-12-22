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


# The language model behind the Genie: any OpenAI-compatible chat endpoint with tool calling.
def llm_base_url() -> str | None:
    return os.getenv("LLM_BASE_URL") or None


def llm_api_key() -> str | None:
    return os.getenv("LLM_API_KEY") or None


def llm_model() -> str | None:
    return os.getenv("LLM_MODEL") or None
