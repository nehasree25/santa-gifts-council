"""Small, non-destructive SQLite schema upgrades."""

from sqlalchemy import Engine, inspect, text


def drop_gift_image_cache(engine: Engine) -> None:
    """Remove obsolete generated-image cache data without touching gift history."""
    if "gift_image_cache" not in inspect(engine).get_table_names():
        return

    with engine.begin() as connection:
        connection.execute(text("DROP TABLE gift_image_cache"))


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


def add_gift_suggestion_history_fields(engine: Engine) -> None:
    """Add optional recommendation fields required by history without losing rows."""
    if engine.dialect.name != "sqlite":
        raise RuntimeError(
            "The gift suggestion history migration currently supports SQLite only."
        )

    inspector = inspect(engine)
    if "gift_suggestions" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("gift_suggestions")}
    missing_columns = {
        "matched_interests": "TEXT NULL",
        "why_it_is_special": "TEXT NULL",
    }

    with engine.begin() as connection:
        for column_name, column_definition in missing_columns.items():
            if column_name not in columns:
                connection.execute(
                    text(
                        "ALTER TABLE gift_suggestions "
                        f"ADD COLUMN {column_name} {column_definition}"
                    )
                )
