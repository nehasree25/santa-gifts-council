"""Small, non-destructive SQLite schema upgrades."""

from sqlalchemy import Engine, inspect, text


def add_gift_suggestion_image_url(engine: Engine) -> None:
    """Add the optional image URL column without replacing existing records."""
    if engine.dialect.name != "sqlite":
        raise RuntimeError("The image_url migration currently supports SQLite only.")

    inspector = inspect(engine)
    if "gift_suggestions" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("gift_suggestions")}
    if "image_url" in columns:
        return

    with engine.begin() as connection:
        connection.execute(
            text("ALTER TABLE gift_suggestions ADD COLUMN image_url TEXT NULL")
        )
