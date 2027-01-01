import os
import sqlite3
import time
from pathlib import Path
from contextlib import contextmanager

DB_PATH = Path(os.environ.get("DB_PATH", str(Path(__file__).resolve().parent / "taskflow.db")))

SCHEMA = """
CREATE TABLE IF NOT EXISTS contributors (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    expertise TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    expertise TEXT NOT NULL,
    priority TEXT NOT NULL DEFAULT 'Normal'
        CHECK(priority IN ('Low', 'Normal', 'High', 'Urgent')),
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK(status IN (
            'draft', 'routing', 'offered', 'accepted',
            'declined', 'failed', 'no_match'
        )),
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    routing_version INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS routing_requests (
    id INTEGER PRIMARY KEY,
    task_id INTEGER NOT NULL REFERENCES tasks(id),
    version INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK(status IN (
            'pending', 'matched', 'no_match',
            'superseded', 'ignored'
        )),
    created_at REAL NOT NULL,
    due_at REAL,
    resolved_at REAL,
    candidate_id INTEGER REFERENCES contributors(id),
    UNIQUE(task_id, version)
);

CREATE TABLE IF NOT EXISTS assignments (
    id INTEGER PRIMARY KEY,
    task_id INTEGER NOT NULL REFERENCES tasks(id),
    contributor_id INTEGER NOT NULL REFERENCES contributors(id),
    source TEXT NOT NULL
        CHECK(source IN ('automatic', 'manual')),
    status TEXT NOT NULL
        CHECK(status IN (
            'offered', 'accepted', 'declined',
            'failed', 'cancelled'
        )),
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS one_active_assignment
ON assignments(task_id)
WHERE status IN ('offered', 'accepted');

CREATE TABLE IF NOT EXISTS audit_events (
    id INTEGER PRIMARY KEY,
    task_id INTEGER NOT NULL REFERENCES tasks(id),
    event_type TEXT NOT NULL,
    actor TEXT NOT NULL,
    details TEXT NOT NULL,
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS audit_task_index
ON audit_events(task_id, created_at);

CREATE INDEX IF NOT EXISTS routing_due_index
ON routing_requests(status, due_at);

CREATE TABLE IF NOT EXISTS app_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def connect():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn


@contextmanager
def transaction():
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def audit(conn, task_id, event_type, actor, details):
    conn.execute(
        """
        INSERT INTO audit_events
        (task_id, event_type, actor, details, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (task_id, event_type, actor, details, time.time())
    )


def initialize():
    conn = connect()
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()

    with transaction() as conn:
        seeded = conn.execute(
            "SELECT value FROM app_meta WHERE key = 'seeded'"
        ).fetchone()

        if seeded:
            return

        contributors = [
            ("Amelia Brooks", "Finance,Data Analysis"),
            ("Daniel Morgan", "Healthcare"),
            ("Sarah Chen", "Data Analysis,Operations"),
            ("James Wilson", "Finance,Operations"),
            ("Maya Patel", "Healthcare,Data Analysis"),
            ("Alex Rivera", "Operations")
        ]

        conn.executemany(
            """
            INSERT INTO contributors (name, expertise)
            VALUES (?, ?)
            """,
            contributors
        )

        tasks = [
            (
                "Quarterly financial review",
                "Review financial performance and identify risks.",
                "Finance", "High"
            ),
            (
                "Clinical research validation",
                "Validate healthcare research findings.",
                "Healthcare", "Urgent"
            ),
            (
                "Customer dataset analysis",
                "Identify trends and anomalies in the dataset.",
                "Data Analysis", "Normal"
            ),
            (
                "Operational workflow review",
                "Evaluate operational efficiency.",
                "Operations", "Low"
            )
        ]

        for title, description, expertise, priority in tasks:
            now = time.time()

            cursor = conn.execute(
                """
                INSERT INTO tasks
                (title, description, expertise, priority,
                 status, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'draft', ?, ?)
                """,
                (title, description, expertise, priority,
                 now, now)
            )

            audit(
                conn, cursor.lastrowid,
                "task_created", "system",
                "Sample task created during initialization."
            )

        conn.execute(
            "INSERT INTO app_meta VALUES ('seeded', '1')"
        )


if __name__ == "__main__":
    initialize()

    conn = connect()
    try:
        tasks = conn.execute(
            "SELECT COUNT(*) FROM tasks"
        ).fetchone()[0]

        contributors = conn.execute(
            "SELECT COUNT(*) FROM contributors"
        ).fetchone()[0]

        print("TaskFlow database initialized successfully.")
        print("Tasks:", tasks)
        print("Contributors:", contributors)
    finally:
        conn.close()