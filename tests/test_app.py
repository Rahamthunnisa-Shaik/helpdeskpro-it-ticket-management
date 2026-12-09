import io
import os
import tempfile
import unittest
from pathlib import Path


class HelpdeskTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tempdir = tempfile.TemporaryDirectory()
        root = Path(cls.tempdir.name)
        os.environ["DATABASE_URL"] = f"sqlite:///{root / 'test.db'}"
        os.environ["SECRET_KEY"] = "test-secret"
        os.environ["MAIL_ENABLED"] = "false"
        os.environ["FLASK_DEBUG"] = "false"
        import app as helpdesk

        cls.helpdesk = helpdesk
        cls.helpdesk.app.config.update(
            TESTING=True,
            WTF_CSRF_ENABLED=False,
            UPLOAD_FOLDER=str(root / "uploads"),
        )
        Path(cls.helpdesk.app.config["UPLOAD_FOLDER"]).mkdir()

    @classmethod
    def tearDownClass(cls):
        with cls.helpdesk.app.app_context():
            cls.helpdesk.db.session.remove()
            cls.helpdesk.db.engine.dispose()

        cls.tempdir.cleanup()

    def setUp(self):
        self.client = self.helpdesk.app.test_client()

    def login(self, email, password):
        return self.client.post(
            "/login", data={"email": email, "password": password}, follow_redirects=True
        )

    def test_employee_ticket_attachment_and_visibility(self):
        response = self.login("employee@helpdesk.local", "Employee123!")
        self.assertEqual(response.status_code, 200)
        response = self.client.post(
            "/tickets/new",
            data={
                "subject": "Email client will not open",
                "description": "Outlook closes immediately after I launch it.",
                "category": "Email",
                "priority": "High",
                "attachments": (io.BytesIO(b"error details"), "error.txt"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Email client will not open", response.data)
        self.assertIn(b"error.txt", response.data)
        with self.helpdesk.app.app_context():
            ticket = self.helpdesk.Ticket.query.filter_by(
                subject="Email client will not open"
            ).first()
            self.assertIsNotNone(ticket.response_due_at)
            self.assertIsNotNone(ticket.resolution_due_at)
            self.assertEqual(len(ticket.history), 2)

    def test_admin_can_assign_and_export(self):
        self.login("admin@helpdesk.local", "Admin123!")
        with self.helpdesk.app.app_context():
            ticket = self.helpdesk.Ticket.query.first()
            tech = self.helpdesk.User.query.filter_by(role="technician").first()
            ticket_id, tech_id = ticket.id, tech.id
        response = self.client.post(
            f"/tickets/{ticket_id}/manage",
            data={
                "status": "In Progress",
                "priority": "High",
                "technician_id": str(tech_id),
                "resolution_note": "",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Ticket updated", response.data)
        csv_response = self.client.get("/reports/csv")
        self.assertEqual(csv_response.status_code, 200)
        self.assertEqual(csv_response.mimetype, "text/csv")
        xlsx_response = self.client.get("/reports/xlsx")
        self.assertEqual(xlsx_response.status_code, 200)
        self.assertIn("spreadsheetml", xlsx_response.mimetype)

    def test_employee_cannot_access_admin_pages(self):
        self.login("employee@helpdesk.local", "Employee123!")
        self.assertEqual(self.client.get("/admin/users").status_code, 403)
        self.assertEqual(self.client.get("/reports/csv").status_code, 403)

    def test_resolution_requires_note(self):
        self.login("admin@helpdesk.local", "Admin123!")
        with self.helpdesk.app.app_context():
            ticket = self.helpdesk.Ticket.query.first()
            ticket_id = ticket.id
        response = self.client.post(
            f"/tickets/{ticket_id}/manage",
            data={"status": "Resolved", "priority": "High", "technician_id": ""},
            follow_redirects=True,
        )
        self.assertIn(b"resolution note is required", response.data)


if __name__ == "__main__":
    unittest.main()
