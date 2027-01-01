import unittest
import tempfile
from pathlib import Path

import database
import routing


class RoutingTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.original_path = database.DB_PATH
        database.DB_PATH = Path(self.temp.name) / "test.db"
        database.initialize()
        self.task = routing.create_task(
            "Test task", "Automated test", "Finance"
        )

    def tearDown(self):
        database.DB_PATH = self.original_path
        self.temp.cleanup()

    def status(self):
        with database.transaction() as conn:
            return routing.get_task(conn, self.task)["status"]

    def process(self):
        with database.transaction() as conn:
            conn.execute(
                "UPDATE routing_requests SET due_at = 0 "
                "WHERE task_id = ? AND due_at IS NOT NULL",
                (self.task,)
            )
        routing.process_due_requests()

    def test_task_creation(self):
        self.assertEqual(self.status(), "draft")

    def test_invalid_title(self):
        with self.assertRaises(ValueError):
            routing.create_task("", "", "Finance")

    def test_automatic_routing(self):
        routing.start_routing(self.task, "match")
        self.process()
        self.assertEqual(self.status(), "offered")

    def test_no_match(self):
        routing.start_routing(self.task, "no_match")
        self.process()
        self.assertEqual(self.status(), "no_match")

    def test_manual_assignment(self):
        routing.manual_assign(self.task, 1)
        self.assertEqual(self.status(), "offered")

    def test_invalid_contributor(self):
        with self.assertRaises(ValueError):
            routing.manual_assign(self.task, 2)
        self.assertEqual(self.status(), "draft")

    def test_accept_assignment(self):
        assignment = routing.manual_assign(self.task, 1)
        routing.respond_to_assignment(
            self.task, assignment, "accepted"
        )
        self.assertEqual(self.status(), "accepted")

    def test_decline_assignment(self):
        assignment = routing.manual_assign(self.task, 1)
        routing.respond_to_assignment(
            self.task, assignment, "declined"
        )
        self.assertEqual(self.status(), "declined")

    def test_failed_assignment(self):
        assignment = routing.manual_assign(self.task, 1)
        routing.respond_to_assignment(
            self.task, assignment, "failed"
        )
        self.assertEqual(self.status(), "failed")

    def test_cancel_routing(self):
        routing.start_routing(self.task, "slow")
        routing.cancel_routing(self.task)
        self.process()
        self.assertEqual(self.status(), "draft")

    def test_late_response_ignored(self):
        routing.start_routing(self.task, "slow")
        routing.manual_assign(self.task, 1)
        self.process()
        self.assertEqual(self.status(), "offered")
        with database.transaction() as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM assignments "
                "WHERE task_id = ?",
                (self.task,)
            ).fetchone()[0]
        self.assertEqual(count, 1)

    def test_accepted_assignment_protected(self):
        assignment = routing.manual_assign(self.task, 1)
        routing.respond_to_assignment(
            self.task, assignment, "accepted"
        )
        with self.assertRaises(ValueError):
            routing.manual_assign(self.task, 4)


if __name__ == "__main__":
    unittest.main()
