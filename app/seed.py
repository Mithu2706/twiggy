"""Load restaurants and dishes from DATASET_DIR. Safe to run more than once.

Usage: python -m app.seed
"""

import json
import sys
from pathlib import Path

from sqlalchemy import func, select

from app import config, db
from app.models import Dish, Restaurant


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
