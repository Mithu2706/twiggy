"""What a deployed server needs: a health route, a safe production start, a seeded database,
the right MCP host names and a limit on the open eval-token endpoint."""

import json
import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import auth, db, seed
from app.main import create_app
from app.models import Dish, Restaurant
from app.routes import eval_routes

MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
LIST_TOOLS = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}


@pytest.fixture
def clean_env(monkeypatch):
    """No deployment variables from the developer's own machine leak into these tests."""
    for name in (
        "APP_ENV", "TOKEN_SECRET", "ALLOWED_HOSTS", "RENDER_EXTERNAL_HOSTNAME", "RAILWAY_PUBLIC_DOMAIN",
        "FLY_APP_NAME", "DATASET_DIR",
    ):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


# ---------- /health ----------


def test_health_needs_no_login_and_says_ok(session):
    with TestClient(create_app(), base_url="http://localhost:8000") as client:
        response = client.get("/health")

    assert response.status_code == 200 and response.json() == {"ok": True}


# ---------- refusing to start with the placeholder secret ----------


@pytest.mark.parametrize("secret", ["change-me", "", "  change-me  "])
def test_production_refuses_the_placeholder_secret(clean_env, secret):
    clean_env.setenv("APP_ENV", "production")
    clean_env.setenv("TOKEN_SECRET", secret)

    with pytest.raises(RuntimeError, match="TOKEN_SECRET"):
        create_app()


def test_production_refuses_a_missing_secret(clean_env):
    clean_env.setenv("APP_ENV", "production")

    with pytest.raises(RuntimeError, match="TOKEN_SECRET"):
        create_app()


def test_production_starts_with_a_real_secret(clean_env):
    clean_env.setenv("APP_ENV", "production")
    clean_env.setenv("TOKEN_SECRET", "a-long-random-value-0123456789abcdef")

    assert create_app() is not None


def test_development_may_keep_the_placeholder(clean_env):
    clean_env.setenv("TOKEN_SECRET", "change-me")

    assert create_app() is not None


# ---------- seeding an empty database ----------


@pytest.fixture
def mini_dataset(tmp_path):
    folder = tmp_path / "dataset"
    folder.mkdir()
    restaurant = dict(
        id="R001", name="Tiny Kitchen", city="Pune", cuisine="Biryani", description="Fine food.",
        lat=18.5, lng=73.8, rating=4.1, open_hours="10:00-22:00", is_open=True, price_band=2,
    )
    dish = dict(
        id="D0001", restaurant_id="R001", name="Veg Biryani", veg_type="veg", jain_friendly=False,
        spice_level=2, allergens=[], price=180, prep_minutes=20, rating=4.0,
    )
    (folder / "restaurants.json").write_text(json.dumps([restaurant]), encoding="utf-8")
    (folder / "dishes.json").write_text(json.dumps([dish]), encoding="utf-8")
    return str(folder)


@pytest.fixture
def empty_db(tmp_path):
    db.configure(str(tmp_path / "empty.db"))
    db.init_db()
    yield
    db.engine.dispose()


def count(model) -> int:
    with db.SessionLocal() as session:
        return session.scalar(select(func.count()).select_from(model))


def test_an_empty_database_is_seeded_from_the_dataset(clean_env, empty_db, mini_dataset):
    assert seed.seed_if_empty(mini_dataset) is True

    assert (count(Restaurant), count(Dish)) == (1, 1)


def test_a_database_with_data_is_left_alone(clean_env, empty_db, mini_dataset):
    seed.seed_if_empty(mini_dataset)
    with db.SessionLocal() as session:  # a restaurant someone changed after seeding
        session.get(Restaurant, "R001").name = "Renamed"
        session.commit()

    assert seed.seed_if_empty(mini_dataset) is False

    with db.SessionLocal() as session:
        assert session.get(Restaurant, "R001").name == "Renamed"


def test_the_dataset_directory_comes_from_the_environment(clean_env, empty_db, mini_dataset):
    clean_env.setenv("DATASET_DIR", mini_dataset)

    assert seed.seed_if_empty() is True


def test_production_stops_when_there_is_no_data_and_no_dataset(clean_env, empty_db, tmp_path):
    clean_env.setenv("APP_ENV", "production")
    clean_env.setenv("TOKEN_SECRET", "a-long-random-value-0123456789abcdef")
    clean_env.setenv("DATASET_DIR", str(tmp_path / "missing"))

    with pytest.raises(RuntimeError, match="DATASET_DIR"):
        seed.seed_if_empty()


def test_the_server_itself_stops_at_startup_in_that_case(clean_env, empty_db, tmp_path):
    clean_env.setenv("APP_ENV", "production")
    clean_env.setenv("TOKEN_SECRET", "a-long-random-value-0123456789abcdef")

    with pytest.raises(RuntimeError, match="DATASET_DIR"):
        with TestClient(create_app()):
            pass


def test_development_only_warns_when_there_is_no_dataset(clean_env, empty_db, caplog):
    with caplog.at_level(logging.WARNING, logger="app.seed"):
        assert seed.seed_if_empty() is False

    assert "DATASET_DIR" in caplog.text


def test_a_dataset_missing_one_file_counts_as_missing(clean_env, empty_db, mini_dataset):
    (Path(mini_dataset) / "dishes.json").unlink()

    assert seed.seed_if_empty(mini_dataset) is False
    assert count(Restaurant) == 0  # nothing half-loaded


# ---------- the MCP endpoint's host check ----------


def list_tools(client, token):
    return client.post("/mcp", json=LIST_TOOLS, headers={**MCP_HEADERS, "Authorization": f"Bearer {token}"})


@pytest.fixture
def token(session, user):
    value = auth.issue_token(session, user)
    session.commit()
    return value


def test_localhost_is_accepted_by_default(clean_env, token):
    with TestClient(create_app(), base_url="http://localhost:8000") as client:
        assert list_tools(client, token).status_code == 200


def test_another_host_is_rejected_by_default(clean_env, token):
    with TestClient(create_app(), base_url="https://twiggy.example.com") as client:
        assert list_tools(client, token).status_code == 421


def test_a_configured_public_host_is_accepted_and_others_are_not(clean_env, token):
    clean_env.setenv("ALLOWED_HOSTS", "twiggy.example.com")

    with TestClient(create_app(), base_url="https://twiggy.example.com") as client:
        assert list_tools(client, token).status_code == 200
    with TestClient(create_app(), base_url="https://evil.example.org") as client:
        assert list_tools(client, token).status_code == 421
    with TestClient(create_app(), base_url="http://localhost:8000") as client:
        assert list_tools(client, token).status_code == 200  # local use keeps working


@pytest.mark.parametrize(
    "variable, value, host",
    [
        ("RENDER_EXTERNAL_HOSTNAME", "twiggy.onrender.com", "twiggy.onrender.com"),
        ("RAILWAY_PUBLIC_DOMAIN", "twiggy.up.railway.app", "twiggy.up.railway.app"),
        ("FLY_APP_NAME", "twiggy", "twiggy.fly.dev"),
    ],
)
def test_the_hosts_name_themselves_through_their_own_variables(clean_env, token, variable, value, host):
    clean_env.setenv(variable, value)

    with TestClient(create_app(), base_url=f"https://{host}") as client:
        assert list_tools(client, token).status_code == 200


def test_production_without_host_names_still_serves_but_warns(clean_env, session, user, caplog):
    clean_env.setenv("APP_ENV", "production")
    clean_env.setenv("TOKEN_SECRET", "a-long-random-value-0123456789abcdef")
    token = auth.issue_token(session, user)  # issued under the production secret, which is mixed into the hash
    session.commit()

    with caplog.at_level(logging.WARNING):
        app = create_app()
    with TestClient(app, base_url="https://anything.example.net") as client:
        assert list_tools(client, token).status_code == 200

    assert "ALLOWED_HOSTS" in caplog.text


def test_the_bearer_token_is_still_required_on_a_public_host(clean_env):
    clean_env.setenv("ALLOWED_HOSTS", "twiggy.example.com")

    with TestClient(create_app(), base_url="https://twiggy.example.com") as client:
        assert client.post("/mcp", json=LIST_TOOLS, headers=MCP_HEADERS).status_code == 401


# ---------- limiting the open eval-token endpoint ----------


def test_eval_tokens_are_limited_per_address(session):
    body = {"diet": "veg", "allergens": [], "city": "Pune"}
    with TestClient(create_app(), base_url="http://localhost:8000") as client:
        codes = [
            client.post("/api/eval/token", json=body).status_code
            for _ in range(eval_routes.EVAL_TOKENS_PER_MINUTE + 1)
        ]

    assert codes[:-1] == [200] * eval_routes.EVAL_TOKENS_PER_MINUTE
    assert codes[-1] == 429


def test_the_limit_leaves_room_for_a_full_eval_run():
    assert eval_routes.EVAL_TOKENS_PER_MINUTE >= 40  # intents.json has 40 requests
