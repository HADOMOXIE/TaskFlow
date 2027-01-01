import os
import json
import logging
import sqlite3
import time

from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

import database
import routing


BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8000"))


def dashboard_data():
    conn = database.connect()

    try:
        conn.execute("BEGIN")

        tasks = conn.execute(
            """
            SELECT t.*,
                   a.id AS assignment_id,
                   a.contributor_id,
                   a.source AS assignment_source,
                   c.name AS contributor_name,
                   r.created_at AS routing_started_at
            FROM tasks t
            LEFT JOIN assignments a
                ON a.task_id = t.id
                AND a.status IN ('offered', 'accepted')
            LEFT JOIN contributors c
                ON c.id = a.contributor_id
            LEFT JOIN routing_requests r
                ON r.task_id = t.id
                AND r.status = 'pending'
                AND r.version = t.routing_version
            ORDER BY
                CASE t.priority
                    WHEN 'Urgent' THEN 1
                    WHEN 'High' THEN 2
                    WHEN 'Normal' THEN 3
                    ELSE 4
                END,
                t.created_at DESC
            """
        ).fetchall()

        contributors = conn.execute(
            "SELECT * FROM contributors ORDER BY name"
        ).fetchall()

        return {
            "tasks": [dict(row) for row in tasks],
            "contributors": [
                {
                    "id": row["id"],
                    "name": row["name"],
                    "expertise": row["expertise"].split(",")
                }
                for row in contributors
            ],
            "expertise": list(routing.EXPERTISE),
            "priorities": list(routing.PRIORITIES),
            "server_time": time.time()
        }

    finally:
        conn.close()


def task_history(task_id):
    conn = database.connect()

    try:
        conn.execute("BEGIN")

        task = routing.get_task(conn, task_id)

        events = conn.execute(
            """
            SELECT * FROM audit_events
            WHERE task_id = ?
            ORDER BY created_at DESC, id DESC
            """,
            (task_id,)
        ).fetchall()

        assignments = conn.execute(
            """
            SELECT a.*, c.name AS contributor_name
            FROM assignments a
            JOIN contributors c
                ON c.id = a.contributor_id
            WHERE a.task_id = ?
            ORDER BY a.id DESC
            """,
            (task_id,)
        ).fetchall()

        requests = conn.execute(
            """
            SELECT id, version, status,
                   created_at, resolved_at
            FROM routing_requests
            WHERE task_id = ?
            ORDER BY id DESC
            """,
            (task_id,)
        ).fetchall()

        return {
            "task": dict(task),
            "events": [dict(row) for row in events],
            "assignments": [
                dict(row) for row in assignments
            ],
            "routing_requests": [
                dict(row) for row in requests
            ]
        }

    finally:
        conn.close()


class TaskFlowHandler(BaseHTTPRequestHandler):

    def send_json(self, data, status=200):
        body = json.dumps(data).encode("utf-8")

        self.send_response(status)
        self.send_header(
            "Content-Type",
            "application/json; charset=utf-8"
        )
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        content_type = self.headers.get("Content-Type", "")

        if content_type.split(";")[0].strip() != "application/json":
            raise ValueError("Expected application/json.")

        length = int(self.headers.get("Content-Length", "0"))

        if length <= 0 or length > 65536:
            raise ValueError("Invalid request body size.")

        data = json.loads(
            self.rfile.read(length).decode("utf-8")
        )

        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object.")

        return data

    def serve_static(self, path):
        files = {
            "/": ("index.html", "text/html"),
            "/index.html": ("index.html", "text/html"),
            "/style.css": ("style.css", "text/css"),
            "/app.js": ("app.js", "application/javascript")
        }

        if path not in files:
            self.send_json({"error": "Not found."}, 404)
            return

        filename, content_type = files[path]
        file_path = STATIC_DIR / filename

        if not file_path.is_file():
            self.send_json({"error": "File not found."}, 404)
            return

        body = file_path.read_bytes()

        self.send_response(200)
        self.send_header(
            "Content-Type",
            content_type + "; charset=utf-8"
        )
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlparse(self.path).path

        try:
            if path == "/api/health":
                self.send_json({
                    "status": "ok",
                    "application": "TaskFlow"
                })

            elif path == "/api/dashboard":
                self.send_json(dashboard_data())

            elif (
                path.startswith("/api/tasks/")
                and path.endswith("/history")
            ):
                parts = path.strip("/").split("/")

                if len(parts) != 4:
                    self.send_json({"error": "Not found."}, 404)
                    return

                task_id = int(parts[2])
                self.send_json(task_history(task_id))

            else:
                self.serve_static(path)

        except ValueError as exc:
            self.send_json({"error": str(exc)}, 400)

        except Exception:
            logging.exception("GET request failed")
            self.send_json(
                {"error": "Internal server error."}, 500
            )

    def do_POST(self):
        path = urlparse(self.path).path

        try:
            data = self.read_json()

            if path == "/api/tasks":
                title = data.get("title", "")
                description = data.get("description", "")
                expertise = data.get("expertise", "")
                priority = data.get("priority", "Normal")

                if not all(
                    isinstance(value, str)
                    for value in (
                        title, description,
                        expertise, priority
                    )
                ):
                    raise ValueError("Invalid task fields.")

                task_id = routing.create_task(
                    title, description,
                    expertise, priority
                )

                self.send_json({
                    "success": True,
                    "task_id": task_id
                }, 201)

                return

            parts = path.strip("/").split("/")

            if (
                len(parts) != 4
                or parts[:2] != ["api", "tasks"]
            ):
                self.send_json({"error": "Not found."}, 404)
                return

            task_id = int(parts[2])
            action = parts[3]

            if action == "route":
                routing.start_routing(
                    task_id,
                    data.get("scenario", "random")
                )

            elif action == "assign":
                routing.manual_assign(
                    task_id,
                    int(data["contributor_id"])
                )

            elif action == "respond":
                routing.respond_to_assignment(
                    task_id,
                    int(data["assignment_id"]),
                    data["outcome"]
                )

            elif action == "cancel":
                routing.cancel_routing(task_id)

            else:
                self.send_json(
                    {"error": "Unknown action."}, 404
                )
                return

            self.send_json({"success": True})

        except (ValueError, KeyError, TypeError) as exc:
            self.send_json({"error": str(exc)}, 400)

        except sqlite3.IntegrityError:
            self.send_json({
                "error": "Conflicting assignment or invalid data."
            }, 409)

        except Exception:
            logging.exception("POST request failed")
            self.send_json(
                {"error": "Internal server error."}, 500
            )


def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s"
    )

    database.initialize()

    server = ThreadingHTTPServer(
        (HOST, PORT),
        TaskFlowHandler
    )

    stop_event = routing.start_worker()

    print("=" * 50)
    print("TaskFlow Assignment Management System")
    print(f"Running at http://{HOST}:{PORT}")
    print("Routing worker is active.")
    print("Press Control+C to stop the server.")
    print("=" * 50)

    try:
        server.serve_forever()

    except KeyboardInterrupt:
        print("\nStopping TaskFlow...")

    finally:
        stop_event.set()
        server.server_close()
        print("Server stopped.")


if __name__ == "__main__":
    main()