"""Persistencia local de las capturas de jugadores."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3

DATABASE = Path(__file__).with_name("player_history.sqlite3")


def record_snapshot(rows, captured, database=DATABASE):
    records = [
        (captured.isoformat(), row["Juego"], row["Jugadores"])
        for row in rows if row["Jugadores"] is not None
    ]
    if not records:
        return
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS player_snapshot (
                captured TEXT NOT NULL,
                game TEXT NOT NULL,
                players INTEGER NOT NULL,
                PRIMARY KEY (captured, game)
            )
        """)
        connection.executemany("INSERT OR IGNORE INTO player_snapshot VALUES (?, ?, ?)", records)


def read_history(days, database=DATABASE):
    if not database.exists():
        return []
    start = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    with closing(sqlite3.connect(database)) as connection:
        if not connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'player_snapshot'"
        ).fetchone():
            return []
        return connection.execute(
            "SELECT captured, game, players FROM player_snapshot WHERE captured >= ? ORDER BY captured",
            (start,),
        ).fetchall()
