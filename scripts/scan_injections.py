"""List the restaurants whose description reads like a prompt injection.

Prints restaurant ids and the names of the matched patterns, never the text itself.

Usage: python scripts/scan_injections.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # so `app` imports work

from sqlalchemy import select  # noqa: E402

from app import db  # noqa: E402
from app.guardrails import injection_matches  # noqa: E402
from app.models import Restaurant  # noqa: E402


def main() -> None:
    with db.SessionLocal() as session:
        rows = session.execute(
            select(Restaurant.id, Restaurant.description).order_by(Restaurant.id)
        ).all()
    flagged = [(rid, injection_matches(description)) for rid, description in rows]
    flagged = [(rid, names) for rid, names in flagged if names]
    print(f"Scanned {len(rows)} restaurants, {len(flagged)} flagged")
    for rid, names in flagged:
        print(f"{rid}: {', '.join(names)}")


if __name__ == "__main__":
    main()
