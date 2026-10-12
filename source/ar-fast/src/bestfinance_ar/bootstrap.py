"""Explicit database installation; application startup never upgrades a database."""
import argparse
import json

from . import runtime
from app.database import engine
from app.infrastructure.database.migrate import DatabaseTarget, migrate_database
from alembic.config import Config
from .identity import IdentityBinding

REVISION = "f4b5c6d7e8f9"


def migrate(expected_revision=None):
    from app.settings import settings
    settings.ensure_directories()
    config = Config()
    config.set_main_option("script_location", str(runtime.CORE_ROOT / "backend/alembic"))
    result = migrate_database(engine, config,
        expected_target=DatabaseTarget.from_engine(engine),
        expected_revision=expected_revision, target_revision=REVISION)
    IdentityBinding.__table__.create(engine, checkfirst=True)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--expected-revision", required=True)
    args = parser.parse_args()
    result = migrate(None if args.expected_revision == "none" else args.expected_revision)
    print(json.dumps({"revision": result.revision, "upgraded": result.upgraded}))


if __name__ == "__main__":
    main()
