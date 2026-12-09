# IT Helpdesk Ticket Management System

A professional internal support portal built with Flask and SQLite. Employees can submit and follow IT issues, administrators can triage and assign work, and technicians can communicate progress through resolution.

## Included features

- Role-based employee, technician and administrator workflows
- Ticket categories, priorities, assignment, comments and resolution notes
- Secure file attachments with allow-listed types and a 10 MB request limit
- Priority-based response and resolution SLAs with overdue indicators
- Mailpit-compatible email notifications for creation, comments and updates
- Search by ticket ID, subject or person; status, priority, technician and SLA filters
- Server-side pagination
- Status analytics and technician workload charts
- CSV and Excel report exports
- Per-ticket audit history
- CSRF protection, security headers, password rules, login lockout and account controls
- Responsive UI for desktop, tablet and mobile

## Quick start

Python 3.10 or newer is recommended.

### Windows PowerShell

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python app.py
```

### macOS / Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

Open `http://127.0.0.1:5000`.

## Demo accounts

| Role | Email | Password |
|---|---|---|
| Admin | `admin@helpdesk.local` | `Admin123!` |
| Technician | `tech@helpdesk.local` | `Tech123!` |
| Employee | `employee@helpdesk.local` | `Employee123!` |

Demo accounts and one sample ticket are created only when the database is empty.

These credentials are for local testing only. Change them before any deployment.

## Mailpit email testing

1. Start Mailpit (its SMTP listener normally uses port 1025 and web UI uses port 8025).
2. Enable mail before starting Flask:

```powershell
$env:MAIL_ENABLED="true"
$env:MAIL_SERVER="127.0.0.1"
$env:MAIL_PORT="1025"
python app.py
```

On macOS/Linux, use `export MAIL_ENABLED=true` instead. Mail delivery failures are logged and never prevent ticket updates.

## Configuration

| Environment variable | Default | Purpose |
|---|---|---|
| `SECRET_KEY` | Development-only value | Session and CSRF signing key |
| `DATABASE_URL` | SQLite under `instance/` | SQLAlchemy database URL |
| `FLASK_DEBUG` | `true` | Flask debug mode |
| `MAIL_ENABLED` | `false` | Enables SMTP notifications |
| `MAIL_SERVER` | `127.0.0.1` | SMTP host |
| `MAIL_PORT` | `1025` | SMTP port |
| `MAIL_FROM` | `helpdesk@company.local` | Sender address |
| `MAIL_USE_TLS` | `false` | Enables STARTTLS |
| `MAIL_USERNAME` / `MAIL_PASSWORD` | Empty | Optional SMTP authentication |

For deployment, always set a long random `SECRET_KEY`, disable debug mode, use HTTPS, set `FLASK_ENV=production`, replace demo credentials, configure backups and use a production WSGI server.

## Tests

```bash
python -m unittest discover -s tests -v
```

Tests use temporary databases and upload folders and do not alter local application data.

## Project structure

```text
it_helpdesk_ticket_management/
├── app.py
├── requirements.txt
├── README.md
├── static/
│   ├── app.css
│   └── app.js
├── templates/
└── tests/
```
