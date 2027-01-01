import random
import time
import threading
import logging

from database import transaction, audit


EXPERTISE = (
    "Finance",
    "Healthcare",
    "Data Analysis",
    "Operations"
)

PRIORITIES = ("Low", "Normal", "High", "Urgent")

SCENARIOS = ("random", "match", "no_match", "unresolved", "slow")


def get_task(conn, task_id):
    task = conn.execute(
        "SELECT * FROM tasks WHERE id = ?",
        (task_id,)
    ).fetchone()

    if task is None:
        raise ValueError("Task not found.")

    return task


def eligible_contributors(conn, expertise):
    rows = conn.execute(
        "SELECT * FROM contributors ORDER BY id"
    ).fetchall()

    return [
        row for row in rows
        if expertise in row["expertise"].split(",")
    ]


def update_status(conn, task_id, status):
    conn.execute(
        """
        UPDATE tasks
        SET status = ?, updated_at = ?
        WHERE id = ?
        """,
        (status, time.time(), task_id)
    )


def create_task(title, description, expertise, priority="Normal"):
    title = title.strip()
    description = description.strip()

    if not title or len(title) > 200:
        raise ValueError("Enter a title of 1 to 200 characters.")

    if expertise not in EXPERTISE:
        raise ValueError("Invalid expertise.")

    if priority not in PRIORITIES:
        raise ValueError("Invalid priority.")

    with transaction() as conn:
        now = time.time()

        cursor = conn.execute(
            """
            INSERT INTO tasks
            (title, description, expertise, priority,
             status, created_at, updated_at)
            VALUES (?, ?, ?, ?, 'draft', ?, ?)
            """,
            (title, description, expertise, priority, now, now)
        )

        task_id = cursor.lastrowid

        audit(
            conn, task_id, "task_created",
            "operator", "New task created."
        )

        return task_id


def supersede_requests(conn, task_id):
    conn.execute(
        """
        UPDATE routing_requests
        SET status = 'superseded', resolved_at = ?
        WHERE task_id = ? AND status = 'pending'
        """,
        (time.time(), task_id)
    )


def start_routing(task_id, scenario="random"):
    if scenario not in SCENARIOS:
        raise ValueError("Invalid routing scenario.")

    with transaction() as conn:
        task = get_task(conn, task_id)

        if task["status"] in ("offered", "accepted"):
            raise ValueError(
                "An active assignment already exists."
            )

        supersede_requests(conn, task_id)

        version = task["routing_version"] + 1
        now = time.time()

        candidates = eligible_contributors(
            conn, task["expertise"]
        )

        candidate_id = (
            random.choice(candidates)["id"]
            if candidates else None
        )

        unresolved = (
            scenario == "unresolved"
            or (
                scenario == "random"
                and random.random() < 0.20
            )
        )

        delay = random.uniform(5, 20)

        if scenario == "match":
            delay = 5

        elif scenario == "slow":
            delay = 20

        elif scenario == "no_match":
            delay = 5
            candidate_id = None

        due_at = None if unresolved else now + delay

        conn.execute(
            """
            UPDATE tasks
            SET status = 'routing',
                routing_version = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (version, now, task_id)
        )

        cursor = conn.execute(
            """
            INSERT INTO routing_requests
            (task_id, version, status, created_at,
             due_at, candidate_id)
            VALUES (?, ?, 'pending', ?, ?, ?)
            """,
            (task_id, version, now, due_at, candidate_id)
        )

        audit(
            conn, task_id, "routing_started",
            "operator",
            f"Routing attempt {version} started."
        )

        return cursor.lastrowid


def create_assignment(conn, task_id, contributor_id, source):
    now = time.time()

    cursor = conn.execute(
        """
        INSERT INTO assignments
        (task_id, contributor_id, source, status,
         created_at, updated_at)
        VALUES (?, ?, ?, 'offered', ?, ?)
        """,
        (task_id, contributor_id, source, now, now)
    )

    update_status(conn, task_id, "offered")

    contributor = conn.execute(
        "SELECT name FROM contributors WHERE id = ?",
        (contributor_id,)
    ).fetchone()

    audit(
        conn, task_id, "assignment_offered",
        source,
        f"Assignment offered to {contributor['name']}."
    )

    return cursor.lastrowid


def process_due_requests():
    processed = 0

    with transaction() as conn:
        now = time.time()

        requests = conn.execute(
            """
            SELECT * FROM routing_requests
            WHERE status IN ('pending', 'superseded')
            AND due_at IS NOT NULL
            AND due_at <= ?
            ORDER BY due_at, id
            """,
            (now,)
        ).fetchall()

        for request in requests:
            task_id = request["task_id"]
            task = get_task(conn, task_id)

            stale = (
                request["status"] != "pending"
                or task["routing_version"] != request["version"]
                or task["status"] != "routing"
            )

            if stale:
                conn.execute(
                    """
                    UPDATE routing_requests
                    SET status = 'ignored', resolved_at = ?
                    WHERE id = ?
                    """,
                    (now, request["id"])
                )

                audit(
                    conn, task_id, "late_response_ignored",
                    "system",
                    "Outdated routing response ignored."
                )

            elif request["candidate_id"] is None:
                conn.execute(
                    """
                    UPDATE routing_requests
                    SET status = 'no_match', resolved_at = ?
                    WHERE id = ?
                    """,
                    (now, request["id"])
                )

                update_status(conn, task_id, "no_match")

                audit(
                    conn, task_id, "routing_no_match",
                    "system",
                    "No suitable contributor was returned."
                )

            else:
                create_assignment(
                    conn, task_id,
                    request["candidate_id"],
                    "automatic"
                )

                conn.execute(
                    """
                    UPDATE routing_requests
                    SET status = 'matched', resolved_at = ?
                    WHERE id = ?
                    """,
                    (now, request["id"])
                )

            processed += 1

    return processed


def manual_assign(task_id, contributor_id):
    with transaction() as conn:
        task = get_task(conn, task_id)

        if task["status"] == "accepted":
            raise ValueError(
                "Accepted assignments cannot be replaced."
            )

        eligible = eligible_contributors(
            conn, task["expertise"]
        )

        if contributor_id not in [row["id"] for row in eligible]:
            raise ValueError(
                "Contributor does not have the required expertise."
            )

        supersede_requests(conn, task_id)

        conn.execute(
            """
            UPDATE tasks
            SET routing_version = routing_version + 1
            WHERE id = ?
            """,
            (task_id,)
        )

        cancelled = conn.execute(
            """
            UPDATE assignments
            SET status = 'cancelled', updated_at = ?
            WHERE task_id = ? AND status = 'offered'
            """,
            (time.time(), task_id)
        )

        if cancelled.rowcount:
            audit(
                conn, task_id, "assignment_cancelled",
                "operator",
                "Previous assignment replaced."
            )

        audit(
            conn, task_id, "manual_intervention",
            "operator",
            "Operator selected a contributor manually."
        )

        return create_assignment(
            conn, task_id, contributor_id, "manual"
        )


def respond_to_assignment(task_id, assignment_id, outcome):
    if outcome not in ("accepted", "declined", "failed"):
        raise ValueError("Invalid assignment outcome.")

    with transaction() as conn:
        task = get_task(conn, task_id)

        if task["status"] != "offered":
            raise ValueError("No pending assignment offer.")

        cursor = conn.execute(
            """
            UPDATE assignments
            SET status = ?, updated_at = ?
            WHERE id = ? AND task_id = ?
            AND status = 'offered'
            """,
            (outcome, time.time(), assignment_id, task_id)
        )

        if cursor.rowcount != 1:
            raise ValueError(
                "Assignment has changed. Refresh and try again."
            )

        update_status(conn, task_id, outcome)

        audit(
            conn, task_id,
            f"assignment_{outcome}",
            "contributor_simulation",
            f"Assignment was {outcome}."
        )


def cancel_routing(task_id):
    with transaction() as conn:
        task = get_task(conn, task_id)

        if task["status"] != "routing":
            raise ValueError("Task is not currently routing.")

        supersede_requests(conn, task_id)

        conn.execute(
            """
            UPDATE tasks
            SET routing_version = routing_version + 1
            WHERE id = ?
            """,
            (task_id,)
        )

        update_status(conn, task_id, "draft")

        audit(
            conn, task_id, "routing_cancelled",
            "operator",
            "Operator cancelled the routing attempt."
        )


def worker_loop(stop_event):
    while not stop_event.is_set():
        try:
            process_due_requests()
        except Exception:
            logging.exception("Routing worker error")

        stop_event.wait(0.5)


def start_worker():
    stop_event = threading.Event()

    thread = threading.Thread(
        target=worker_loop,
        args=(stop_event,),
        daemon=True
    )

    thread.start()

    return stop_event