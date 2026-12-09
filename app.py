import csv
import io
import os
import re
import smtplib
import uuid
from datetime import datetime, timedelta
from email.message import EmailMessage
from functools import wraps
from pathlib import Path

from flask import (
    Flask,
    abort,
    flash,
    redirect,
    render_template,
    request,
    send_file,
    send_from_directory,
    url_for,
)
from flask_login import (
    LoginManager,
    UserMixin,
    current_user,
    login_required,
    login_user,
    logout_user,
)
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect
from openpyxl import Workbook
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename


BASE_DIR = Path(__file__).resolve().parent
STATUSES = ["Open", "In Progress", "Pending", "Resolved", "Closed"]
PRIORITIES = ["Low", "Medium", "High", "Critical"]
CATEGORIES = ["Hardware", "Software", "Network", "Email", "Access", "Other"]
ROLES = ["employee", "technician", "admin"]
SLA_HOURS = {
    "Low": (24, 120),
    "Medium": (8, 72),
    "High": (4, 24),
    "Critical": (1, 8),
}
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "gif", "pdf", "txt", "log", "docx", "xlsx"}

app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.environ.get("SECRET_KEY", "dev-only-change-me"),
    SQLALCHEMY_DATABASE_URI=os.environ.get(
        "DATABASE_URL", f"sqlite:///{BASE_DIR / 'instance' / 'helpdesk.db'}"
    ),
    SQLALCHEMY_TRACK_MODIFICATIONS=False,
    MAX_CONTENT_LENGTH=10 * 1024 * 1024,
    UPLOAD_FOLDER=str(BASE_DIR / "uploads"),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("FLASK_ENV") == "production",
    REMEMBER_COOKIE_HTTPONLY=True,
    REMEMBER_COOKIE_SAMESITE="Lax",
)
(BASE_DIR / "instance").mkdir(exist_ok=True)
Path(app.config["UPLOAD_FOLDER"]).mkdir(exist_ok=True)

db = SQLAlchemy(app)
csrf = CSRFProtect(app)
login_manager = LoginManager(app)
login_manager.login_view = "login"
login_manager.login_message_category = "warning"


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(150), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="employee")
    active = db.Column(db.Boolean, nullable=False, default=True)
    failed_login_attempts = db.Column(db.Integer, nullable=False, default=0)
    locked_until = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    @property
    def is_active(self):
        return self.active

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


class Ticket(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    subject = db.Column(db.String(180), nullable=False)
    description = db.Column(db.Text, nullable=False)
    category = db.Column(db.String(40), nullable=False)
    priority = db.Column(db.String(20), nullable=False, default="Medium", index=True)
    status = db.Column(db.String(30), nullable=False, default="Open", index=True)
    requester_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    technician_id = db.Column(db.Integer, db.ForeignKey("user.id"), index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    first_responded_at = db.Column(db.DateTime)
    response_due_at = db.Column(db.DateTime)
    resolution_due_at = db.Column(db.DateTime)
    resolved_at = db.Column(db.DateTime)
    resolution_note = db.Column(db.Text, default="")

    requester = db.relationship("User", foreign_keys=[requester_id], backref="requested_tickets")
    technician = db.relationship("User", foreign_keys=[technician_id], backref="assigned_tickets")

    @property
    def reference(self):
        return f"HD-{self.id:05d}"

    @property
    def is_overdue(self):
        return (
            self.status not in ("Resolved", "Closed")
            and self.resolution_due_at is not None
            and self.resolution_due_at < datetime.utcnow()
        )

    @property
    def response_overdue(self):
        return (
            self.first_responded_at is None
            and self.response_due_at is not None
            and self.response_due_at < datetime.utcnow()
        )


class Comment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    ticket_id = db.Column(db.Integer, db.ForeignKey("ticket.id"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    message = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    user = db.relationship("User")
    ticket = db.relationship(
        "Ticket", backref=db.backref("comments", lazy=True, cascade="all, delete-orphan")
    )


class Attachment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    ticket_id = db.Column(db.Integer, db.ForeignKey("ticket.id"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    original_name = db.Column(db.String(255), nullable=False)
    stored_name = db.Column(db.String(255), unique=True, nullable=False)
    content_type = db.Column(db.String(120))
    size = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    user = db.relationship("User")
    ticket = db.relationship(
        "Ticket", backref=db.backref("attachments", lazy=True, cascade="all, delete-orphan")
    )


class AuditLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    ticket_id = db.Column(db.Integer, db.ForeignKey("ticket.id"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    action = db.Column(db.String(80), nullable=False)
    details = db.Column(db.Text, default="")
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    user = db.relationship("User")
    ticket = db.relationship(
        "Ticket", backref=db.backref("history", lazy=True, cascade="all, delete-orphan")
    )


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


def role_required(*roles):
    def decorator(func):
        @wraps(func)
        def wrapped(*args, **kwargs):
            if not current_user.is_authenticated:
                return login_manager.unauthorized()
            if current_user.role not in roles:
                abort(403)
            return func(*args, **kwargs)

        return wrapped

    return decorator


def valid_email(value):
    return bool(re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value))


def valid_password(value):
    return (
        len(value) >= 8
        and any(c.isupper() for c in value)
        and any(c.islower() for c in value)
        and any(c.isdigit() for c in value)
    )


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def set_sla(ticket):
    response_hours, resolution_hours = SLA_HOURS[ticket.priority]
    baseline = ticket.created_at or datetime.utcnow()
    ticket.response_due_at = baseline + timedelta(hours=response_hours)
    ticket.resolution_due_at = baseline + timedelta(hours=resolution_hours)


def add_audit(ticket, action, details="", user=None):
    actor = user if user is not None else (current_user if current_user.is_authenticated else None)
    db.session.add(
        AuditLog(
            ticket_id=ticket.id,
            user_id=actor.id if actor else None,
            action=action,
            details=details,
        )
    )


def send_notification(subject, recipients, body):
    recipients = sorted({address for address in recipients if address})
    if not recipients or os.environ.get("MAIL_ENABLED", "false").lower() != "true":
        return
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = os.environ.get("MAIL_FROM", "helpdesk@company.local")
    message["To"] = ", ".join(recipients)
    message.set_content(body)
    try:
        host = os.environ.get("MAIL_SERVER", "127.0.0.1")
        port = int(os.environ.get("MAIL_PORT", "1025"))
        with smtplib.SMTP(host, port, timeout=5) as server:
            if os.environ.get("MAIL_USE_TLS", "false").lower() == "true":
                server.starttls()
            username = os.environ.get("MAIL_USERNAME")
            if username:
                server.login(username, os.environ.get("MAIL_PASSWORD", ""))
            server.send_message(message)
    except (OSError, smtplib.SMTPException) as exc:
        app.logger.warning("Email notification could not be sent: %s", exc)


def ticket_recipients(ticket):
    addresses = [ticket.requester.email]
    if ticket.technician:
        addresses.append(ticket.technician.email)
    return addresses


def save_attachments(ticket):
    candidates = [
        uploaded
        for uploaded in request.files.getlist("attachments")
        if uploaded and uploaded.filename
    ]
    for uploaded in candidates:
        if not allowed_file(uploaded.filename):
            raise ValueError(f"{uploaded.filename}: file type is not allowed.")
    saved = []
    for uploaded in candidates:
        original = secure_filename(uploaded.filename)
        extension = original.rsplit(".", 1)[1].lower()
        stored = f"{uuid.uuid4().hex}.{extension}"
        destination = Path(app.config["UPLOAD_FOLDER"]) / stored
        uploaded.save(destination)
        attachment = Attachment(
            ticket_id=ticket.id,
            user_id=current_user.id,
            original_name=original,
            stored_name=stored,
            content_type=uploaded.mimetype,
            size=destination.stat().st_size,
        )
        db.session.add(attachment)
        saved.append(original)
    return saved


def get_visible_ticket(ticket_id):
    ticket = db.get_or_404(Ticket, ticket_id)
    allowed = (
        current_user.role == "admin"
        or ticket.requester_id == current_user.id
        or ticket.technician_id == current_user.id
        or (current_user.role == "technician" and ticket.technician_id is None)
    )
    if not allowed:
        abort(403)
    return ticket


def visible_ticket_query():
    query = Ticket.query
    if current_user.role == "technician":
        query = query.filter(
            (Ticket.technician_id == current_user.id) | Ticket.technician_id.is_(None)
        )
    elif current_user.role == "employee":
        query = query.filter(Ticket.requester_id == current_user.id)
    return query


def apply_ticket_filters(query):
    search = request.args.get("q", "").strip()
    status = request.args.get("status", "")
    priority = request.args.get("priority", "")
    technician = request.args.get("technician", "")
    if search:
        term = f"%{search}%"
        conditions = [
            Ticket.subject.ilike(term),
            Ticket.description.ilike(term),
            Ticket.requester.has(User.name.ilike(term)),
            Ticket.technician.has(User.name.ilike(term)),
        ]
        numeric = search.upper().replace("HD-", "")
        if numeric.isdigit():
            conditions.append(Ticket.id == int(numeric))
        query = query.filter(db.or_(*conditions))
    if status in STATUSES:
        query = query.filter(Ticket.status == status)
    if priority in PRIORITIES:
        query = query.filter(Ticket.priority == priority)
    if technician.isdigit() and current_user.role == "admin":
        query = query.filter(Ticket.technician_id == int(technician))
    if request.args.get("overdue") == "1":
        query = query.filter(
            Ticket.status.notin_(["Resolved", "Closed"]),
            Ticket.resolution_due_at < datetime.utcnow(),
        )
    return query


@app.context_processor
def inject_constants():
    return {
        "STATUSES": STATUSES,
        "PRIORITIES": PRIORITIES,
        "CATEGORIES": CATEGORIES,
        "now": datetime.utcnow,
    }


@app.template_filter("filesize")
def filesize(value):
    if value < 1024:
        return f"{value} B"
    if value < 1024 * 1024:
        return f"{value / 1024:.1f} KB"
    return f"{value / (1024 * 1024):.1f} MB"


@app.after_request
def security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    return response


@app.route("/")
def index():
    return redirect(url_for("dashboard" if current_user.is_authenticated else "login"))


@app.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if len(name) < 2 or not valid_email(email):
            flash("Enter a valid name and email address.", "danger")
        elif not valid_password(password):
            flash(
                "Password must have 8+ characters with uppercase, lowercase and a number.",
                "danger",
            )
        elif User.query.filter_by(email=email).first():
            flash("An account with that email already exists.", "danger")
        else:
            user = User(name=name, email=email, role="employee")
            user.set_password(password)
            db.session.add(user)
            db.session.commit()
            flash("Account created. You can now sign in.", "success")
            return redirect(url_for("login"))
    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = User.query.filter_by(email=email).first()
        if user and user.locked_until and user.locked_until > datetime.utcnow():
            flash("Account temporarily locked. Please try again later.", "danger")
        elif user and user.active and user.check_password(password):
            user.failed_login_attempts = 0
            user.locked_until = None
            db.session.commit()
            login_user(user, remember=request.form.get("remember") == "on")
            next_url = request.args.get("next")
            if not next_url or not next_url.startswith("/"):
                next_url = url_for("dashboard")
            return redirect(next_url)
        else:
            if user:
                user.failed_login_attempts += 1
                if user.failed_login_attempts >= 5:
                    user.locked_until = datetime.utcnow() + timedelta(minutes=15)
                    user.failed_login_attempts = 0
                db.session.commit()
            flash("Invalid email or password.", "danger")
    return render_template("login.html")


@app.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    flash("You have been signed out.", "info")
    return redirect(url_for("login"))


@app.route("/dashboard")
@login_required
def dashboard():
    base_query = visible_ticket_query()
    all_visible = base_query.all()
    counts = {status: sum(1 for ticket in all_visible if ticket.status == status) for status in STATUSES}
    counts["Total"] = len(all_visible)
    counts["Overdue"] = sum(1 for ticket in all_visible if ticket.is_overdue)
    filtered = apply_ticket_filters(base_query).order_by(Ticket.created_at.desc())
    page = request.args.get("page", 1, type=int)
    pagination = filtered.paginate(page=page, per_page=10, error_out=False)
    technicians = User.query.filter_by(role="technician", active=True).order_by(User.name).all()
    workload = []
    if current_user.role == "admin":
        for tech in technicians:
            workload.append(
                {
                    "name": tech.name,
                    "count": Ticket.query.filter(
                        Ticket.technician_id == tech.id,
                        Ticket.status.notin_(["Resolved", "Closed"]),
                    ).count(),
                }
            )
    return render_template(
        "dashboard.html",
        tickets=pagination.items,
        pagination=pagination,
        counts=counts,
        status_values=[counts[status] for status in STATUSES],
        technicians=technicians,
        workload=workload,
    )


@app.route("/tickets/new", methods=["GET", "POST"])
@login_required
def new_ticket():
    if request.method == "POST":
        subject = request.form.get("subject", "").strip()
        description = request.form.get("description", "").strip()
        category = request.form.get("category", "")
        priority = request.form.get("priority", "Medium")
        if (
            len(subject) < 4
            or len(description) < 10
            or category not in CATEGORIES
            or priority not in PRIORITIES
        ):
            flash("Complete all fields with a clear subject and description.", "danger")
        else:
            ticket = Ticket(
                subject=subject,
                description=description,
                category=category,
                priority=priority,
                requester_id=current_user.id,
            )
            db.session.add(ticket)
            db.session.flush()
            set_sla(ticket)
            try:
                saved = save_attachments(ticket)
            except ValueError as exc:
                db.session.rollback()
                flash(str(exc), "danger")
                return render_template("new_ticket.html")
            add_audit(ticket, "Ticket created", f"Priority: {priority}; Category: {category}")
            if saved:
                add_audit(ticket, "Attachments added", ", ".join(saved))
            db.session.commit()
            send_notification(
                f"[{ticket.reference}] New support ticket",
                [current_user.email]
                + [
                    user.email
                    for user in User.query.filter_by(role="admin", active=True).all()
                ],
                f"Ticket '{ticket.subject}' was created by {current_user.name}.",
            )
            flash(f"Ticket {ticket.reference} created successfully.", "success")
            return redirect(url_for("ticket_detail", ticket_id=ticket.id))
    return render_template("new_ticket.html")


@app.route("/tickets/<int:ticket_id>", methods=["GET", "POST"])
@login_required
def ticket_detail(ticket_id):
    ticket = get_visible_ticket(ticket_id)
    if request.method == "POST":
        message = request.form.get("message", "").strip()
        if len(message) < 2:
            flash("Enter a comment before posting.", "danger")
        else:
            db.session.add(Comment(ticket_id=ticket.id, user_id=current_user.id, message=message))
            if current_user.role in ("admin", "technician") and ticket.first_responded_at is None:
                ticket.first_responded_at = datetime.utcnow()
            add_audit(ticket, "Comment added")
            db.session.commit()
            send_notification(
                f"[{ticket.reference}] New comment",
                ticket_recipients(ticket),
                f"{current_user.name} commented on '{ticket.subject}':\n\n{message}",
            )
            flash("Comment added.", "success")
        return redirect(url_for("ticket_detail", ticket_id=ticket.id))
    technicians = User.query.filter_by(role="technician", active=True).order_by(User.name).all()
    return render_template("ticket_detail.html", ticket=ticket, technicians=technicians)


@app.route("/tickets/<int:ticket_id>/attachments", methods=["POST"])
@login_required
def add_attachment(ticket_id):
    ticket = get_visible_ticket(ticket_id)
    try:
        saved = save_attachments(ticket)
        if not saved:
            flash("Choose at least one file.", "warning")
        else:
            add_audit(ticket, "Attachments added", ", ".join(saved))
            db.session.commit()
            send_notification(
                f"[{ticket.reference}] Attachments added",
                ticket_recipients(ticket),
                f"{current_user.name} added: {', '.join(saved)}",
            )
            flash(f"Uploaded {len(saved)} attachment(s).", "success")
    except ValueError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    return redirect(url_for("ticket_detail", ticket_id=ticket.id))


@app.route("/attachments/<int:attachment_id>")
@login_required
def download_attachment(attachment_id):
    attachment = db.get_or_404(Attachment, attachment_id)
    get_visible_ticket(attachment.ticket_id)
    return send_from_directory(
        app.config["UPLOAD_FOLDER"],
        attachment.stored_name,
        as_attachment=True,
        download_name=attachment.original_name,
    )


@app.route("/tickets/<int:ticket_id>/manage", methods=["POST"])
@login_required
@role_required("admin", "technician")
def manage_ticket(ticket_id):
    ticket = db.get_or_404(Ticket, ticket_id)
    if current_user.role == "technician" and ticket.technician_id not in (None, current_user.id):
        abort(403)
    old_status, old_priority, old_technician = ticket.status, ticket.priority, ticket.technician
    status = request.form.get("status", ticket.status)
    priority = request.form.get("priority", ticket.priority)
    technician_id = request.form.get("technician_id", "")
    resolution_note = request.form.get("resolution_note", "").strip()
    if status not in STATUSES or priority not in PRIORITIES:
        abort(400)
    if status in ("Resolved", "Closed") and not (resolution_note or ticket.resolution_note):
        flash("A resolution note is required before resolving or closing a ticket.", "danger")
        return redirect(url_for("ticket_detail", ticket_id=ticket.id))
    ticket.status = status
    ticket.priority = priority
    if priority != old_priority:
        set_sla(ticket)
    if current_user.role == "admin":
        if technician_id:
            technician = db.session.get(User, int(technician_id))
            if not technician or technician.role != "technician" or not technician.active:
                abort(400)
            ticket.technician_id = technician.id
        else:
            ticket.technician_id = None
    elif ticket.technician_id is None:
        ticket.technician_id = current_user.id
    if current_user.role in ("admin", "technician") and ticket.first_responded_at is None:
        ticket.first_responded_at = datetime.utcnow()
    if resolution_note:
        ticket.resolution_note = resolution_note
    if status in ("Resolved", "Closed") and old_status not in ("Resolved", "Closed"):
        ticket.resolved_at = datetime.utcnow()
    elif status not in ("Resolved", "Closed"):
        ticket.resolved_at = None
    changes = []
    if old_status != ticket.status:
        changes.append(f"Status: {old_status} → {ticket.status}")
    if old_priority != ticket.priority:
        changes.append(f"Priority: {old_priority} → {ticket.priority}")
    if (old_technician.id if old_technician else None) != ticket.technician_id:
        changes.append(
            f"Assigned to: {ticket.technician.name if ticket.technician else 'Unassigned'}"
        )
    if resolution_note:
        changes.append("Resolution note updated")
    add_audit(ticket, "Ticket updated", "; ".join(changes) or "No field changes")
    db.session.commit()
    send_notification(
        f"[{ticket.reference}] Ticket updated",
        ticket_recipients(ticket),
        f"{current_user.name} updated '{ticket.subject}'.\n\n" + "\n".join(changes),
    )
    flash("Ticket updated.", "success")
    return redirect(url_for("ticket_detail", ticket_id=ticket.id))


@app.route("/reports/<format>")
@login_required
@role_required("admin")
def export_report(format):
    tickets = apply_ticket_filters(Ticket.query).order_by(Ticket.created_at.desc()).all()
    headers = [
        "Ticket ID",
        "Subject",
        "Category",
        "Priority",
        "Status",
        "Requester",
        "Technician",
        "Created (UTC)",
        "Resolution due (UTC)",
        "Resolved (UTC)",
    ]
    rows = [
        [
            ticket.reference,
            ticket.subject,
            ticket.category,
            ticket.priority,
            ticket.status,
            ticket.requester.name,
            ticket.technician.name if ticket.technician else "",
            ticket.created_at.strftime("%Y-%m-%d %H:%M"),
            ticket.resolution_due_at.strftime("%Y-%m-%d %H:%M")
            if ticket.resolution_due_at
            else "",
            ticket.resolved_at.strftime("%Y-%m-%d %H:%M") if ticket.resolved_at else "",
        ]
        for ticket in tickets
    ]
    stamp = datetime.utcnow().strftime("%Y%m%d")
    if format == "csv":
        stream = io.StringIO()
        writer = csv.writer(stream)
        writer.writerow(headers)
        writer.writerows(rows)
        return send_file(
            io.BytesIO(stream.getvalue().encode("utf-8-sig")),
            mimetype="text/csv",
            as_attachment=True,
            download_name=f"helpdesk-report-{stamp}.csv",
        )
    if format == "xlsx":
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Tickets"
        sheet.append(headers)
        for row in rows:
            sheet.append(row)
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for column in sheet.columns:
            sheet.column_dimensions[column[0].column_letter].width = min(
                max(len(str(cell.value or "")) for cell in column) + 2, 45
            )
        output = io.BytesIO()
        workbook.save(output)
        output.seek(0)
        return send_file(
            output,
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            as_attachment=True,
            download_name=f"helpdesk-report-{stamp}.xlsx",
        )
    abort(404)


@app.route("/admin/users", methods=["GET", "POST"])
@login_required
@role_required("admin")
def users():
    if request.method == "POST":
        user = db.session.get(User, request.form.get("user_id", type=int))
        role = request.form.get("role")
        if not user or role not in ROLES:
            abort(400)
        if user.id == current_user.id and request.form.get("active") != "on":
            flash("You cannot deactivate your own account.", "danger")
            return redirect(url_for("users"))
        user.role = role
        user.active = request.form.get("active") == "on"
        if request.form.get("unlock") == "1":
            user.failed_login_attempts = 0
            user.locked_until = None
        db.session.commit()
        flash(f"Updated account for {user.name}.", "success")
        return redirect(url_for("users"))
    all_users = User.query.order_by(User.created_at.desc()).all()
    return render_template("users.html", users=all_users)


@app.errorhandler(400)
def bad_request(_):
    return render_template("error.html", code=400, message="The submitted request was invalid."), 400


@app.errorhandler(403)
def forbidden(_):
    return render_template(
        "error.html", code=403, message="You do not have permission to view this page."
    ), 403


@app.errorhandler(404)
def not_found(_):
    return render_template(
        "error.html", code=404, message="The requested page or ticket was not found."
    ), 404


@app.errorhandler(413)
def too_large(_):
    flash("Upload is too large. The total request limit is 10 MB.", "danger")
    return redirect(request.referrer or url_for("dashboard"))


def seed_demo():
    if User.query.count() != 0:
        return
    demo = [
        ("System Admin", "admin@helpdesk.local", "Admin123!", "admin"),
        ("Alex Technician", "tech@helpdesk.local", "Tech123!", "technician"),
        ("Sam Employee", "employee@helpdesk.local", "Employee123!", "employee"),
    ]
    for name, email, password, role in demo:
        user = User(name=name, email=email, role=role)
        user.set_password(password)
        db.session.add(user)
    db.session.commit()
    employee = User.query.filter_by(email="employee@helpdesk.local").first()
    ticket = Ticket(
        subject="Cannot connect to office Wi-Fi",
        description="My laptop connects to Wi-Fi but cannot access internal company resources.",
        category="Network",
        priority="High",
        requester_id=employee.id,
    )
    db.session.add(ticket)
    db.session.flush()
    set_sla(ticket)
    add_audit(ticket, "Ticket created", "Demo ticket", user=employee)
    db.session.commit()


with app.app_context():
    db.create_all()
    seed_demo()


if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG", "true").lower() == "true")
