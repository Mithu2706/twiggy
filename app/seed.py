"""Load restaurants and dishes from DATASET_DIR. Safe to run more than once.

Usage: python -m app.seed
"""

import json
import logging
import sys
from pathlib import Path

from sqlalchemy import func, select

from app import config, db
from app.models import Dish, Restaurant

logger = logging.getLogger(__name__)


def seed(dataset_dir: str) -> tuple[int, int]:
    """Insert or update every row by its id, then return the table counts."""
    folder = Path(dataset_dir)
    restaurants = json.loads((folder / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((folder / "dishes.json").read_text(encoding="utf-8"))

    db.init_db()
    with db.SessionLocal() as session:
        for row in restaurants:
            session.merge(Restaurant(**row))  # merge = update if the id exists, else insert
        session.flush()  # restaurants must exist before dishes can point at them
        for row in dishes:
            session.merge(Dish(**row))
        session.commit()
        return (
            session.scalar(select(func.count()).select_from(Restaurant)),
            session.scalar(select(func.count()).select_from(Dish)),
        )


def seed_if_empty(dataset_dir: str | None = None) -> bool:
    """Called at server start. Loads the dataset only if the database has no restaurants.

    Returns True if it seeded. With no dataset it logs a warning, or in production refuses to
    start: a deployed server with an empty menu would look healthy and be useless.
    """
    dataset_dir = dataset_dir or config.dataset_dir()
    db.init_db()
    with db.SessionLocal() as session:
        if session.scalar(select(func.count()).select_from(Restaurant)):
            return False
    if dataset_dir and Path(dataset_dir, "restaurants.json").is_file() and Path(dataset_dir, "dishes.json").is_file():
        restaurant_count, dish_count = seed(dataset_dir)
        logger.info("Seeded an empty database: %s restaurants, %s dishes", restaurant_count, dish_count)
        return True
    message = (
        "The database has no restaurants and no dataset was found. Put restaurants.json and dishes.json "
        "in a folder on this machine and set DATASET_DIR to it (see README, 'Deploy')."
    )
    if config.is_production():
        raise RuntimeError(message)
    logger.warning(message)
    return False


def main() -> None:
    dataset_dir = config.dataset_dir()
    if not dataset_dir:
        sys.exit("DATASET_DIR is not set. Add it to .env (see .env.example).")
    if not Path(dataset_dir, "restaurants.json").is_file():
        sys.exit(f"restaurants.json not found in DATASET_DIR: {dataset_dir}")
    restaurant_count, dish_count = seed(dataset_dir)
    print(f"Seeded {config.db_path()}: {restaurant_count} restaurants, {dish_count} dishes")


if __name__ == "__main__":
    main()
