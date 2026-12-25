"""
ResearchMind — Flask backend.

This Flask UI imports the shared backend modules — db.py, agents.py, export.py,
logging_config.py — unchanged, against the same function signatures:

    db:              EmailTakenError, InvalidCredentialsError,
                      authenticate_user(email, password) -> dict(id, username, email)
                      create_user(username, email, password) -> dict(id, username, email)
                      init_db(), get_history_for_user(user_id) -> list[dict]
                      save_history_entry(user_id, topic, score, revisions, state)
                      delete_history_entry(entry_id, user_id), clear_history_for_user(user_id)
    logging_config:  setup_logging(), enable_langsmith_tracing() -> bool
    agents:          MAX_REVISIONS, PASS_SCORE, research_graph (LangGraph graph,
                      .stream({...}, stream_mode="values") -> yields state dicts)
    export:          to_docx_bytes(topic, report_markdown) -> bytes
                      to_pdf_bytes(topic, report_markdown) -> bytes

If any of those differ from your actual modules, the call sites below are
the only places that need adjusting.
"""
import io
import json
import os
import secrets
import time
from functools import wraps

from flask import (
    Flask,
    Response,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)

from db import (
    EmailTakenError,
    InvalidCredentialsError,
    authenticate_user,
    clear_history_for_user,
    create_user,
    delete_history_entry,
    get_history_for_user,
    init_db,
    save_history_entry,
)
from export import to_docx_bytes, to_pdf_bytes
from logging_config import enable_langsmith_tracing, setup_logging

setup_logging()
TRACING_ON = enable_langsmith_tracing()
init_db()

from agents import (
    MAX_REVISIONS,
    PASS_SCORE,
    RESEARCH_FORMATS,
    SOURCE_FOCUS_HINTS,
    research_graph,
)

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY")
if not app.secret_key:
    if os.environ.get("FLASK_ENV") == "production" or os.environ.get("APP_ENV") == "production":
        raise RuntimeError("SECRET_KEY is required in production.")
    app.secret_key = "dev-only-change-me"

app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "").lower() in {"1", "true", "yes"},
    MAX_CONTENT_LENGTH=2 * 1024 * 1024,
)

TOPIC_MAX_LENGTH = 500


def csrf_token() -> str:
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


@app.before_request
def validate_csrf():
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        supplied = request.headers.get("X-CSRF-Token", "")
        if not supplied or not secrets.compare_digest(supplied, csrf_token()):
            return jsonify({"error": "Invalid or missing CSRF token"}), 403


@app.after_request
def add_security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "img-src 'self' data: https://fonts.gstatic.com; "
        "style-src 'self' https://fonts.googleapis.com 'unsafe-inline'; "
        "font-src 'self' https://fonts.gstatic.com; "
        "script-src 'self'"
    )
    return response

STEP_META = [
    {"key": "search", "num": "01", "icon": "🔍", "title": "Search Agent",
     "desc": "Runs two targeted queries for source diversity"},
    {"key": "scrape", "num": "02", "icon": "🕸", "title": "Scraper",
     "desc": "Reads top 3 sources in parallel (HTML + PDF)"},
    {"key": "write", "num": "03", "icon": "✎", "title": "Writer",
     "desc": "Drafts the report from the gathered research"},
    {"key": "fact_check", "num": "04", "icon": "✓", "title": "Fact-Checker",
     "desc": "Flags claims not backed by sources"},
    {"key": "critic", "num": "05", "icon": "◈", "title": "Critic",
     "desc": f"Pass threshold: {PASS_SCORE}/10 · max {MAX_REVISIONS} revisions"},
    {"key": "finalize", "num": "06", "icon": "▣", "title": "Finalize",
     "desc": "Assembles report + citation list"},
]

SOURCE_FOCUS_LABELS = {
    "balanced": "Balanced sources",
    "academic": "Academic & scientific",
    "official": "Official & primary",
    "news": "Established news",
}


# ── Auth helpers ──────────────────────────────────────────────────────────────
def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user" not in session:
            if request.path.startswith("/api/"):
                return jsonify({"error": "Not authenticated"}), 401
            return redirect(url_for("login_page"))
        return view(*args, **kwargs)
    return wrapped


def current_user():
    return session.get("user")


# ── Pipeline status logic ─────────────────────────────────────────────────
def compute_statuses(state: dict, running: bool) -> dict:
    has_score = state.get("score") is not None
    failed_step = state.get("_failed_step")

    def status_for(step: str) -> str:
        if step == "search":
            return "done" if state.get("sources") else ("running" if running else "waiting")
        if step == "scrape":
            if not state.get("sources"):
                return "waiting"
            return "done" if any(s.get("content") for s in state["sources"]) or state.get("draft") else ("running" if running else "waiting")
        if step == "write":
            if not state.get("draft"):
                return "running" if running and state.get("sources") else "waiting"
            return "done"
        if step == "fact_check":
            if not state.get("draft"):
                return "waiting"
            return "done" if state.get("fact_check_notes") else ("running" if running else "waiting")
        if step == "critic":
            if not state.get("fact_check_notes"):
                return "waiting"
            return "done" if has_score else ("running" if running else "waiting")
        if step == "finalize":
            return "done" if state.get("final_report") else "waiting"
        return "waiting"

    statuses = {m["key"]: status_for(m["key"]) for m in STEP_META}
    if failed_step and statuses.get(failed_step) in ("waiting", "running"):
        statuses[failed_step] = "failed"
    return statuses


def pipeline_frame(state: dict, running: bool) -> dict:
    revision_count = state.get("revision_count", 0)
    statuses = compute_statuses(state, running)
    done_count = sum(1 for v in statuses.values() if v == "done")
    revising = (
        running and revision_count > 0
        and not state.get("final_report")
        and statuses.get("write") != "failed"
    )
    if revising:
        statuses = dict(statuses)
        statuses["write"] = "revising"
    return {
        "statuses": statuses,
        "done_count": done_count,
        "total": len(STEP_META),
        "pct": round(done_count / len(STEP_META) * 100),
        "revision_count": revision_count,
        "stage_timings": state.get("stage_timings", {}),
    }


def sse_event(event_type: str, payload: dict) -> str:
    return f"event: {event_type}\ndata: {json.dumps(payload)}\n\n"


# ── Pages ─────────────────────────────────────────────────────────────────────
@app.route("/login")
def login_page():
    if "user" in session:
        return redirect(url_for("index"))
    return render_template("login.html", csrf_token=csrf_token())


@app.route("/")
@login_required
def index():
    user = current_user()
    history = get_history_for_user(user["id"])
    return render_template(
        "index.html",
        user=user,
        history=history,
        step_meta=STEP_META,
        max_revisions=MAX_REVISIONS,
        pass_score=PASS_SCORE,
        tracing_on=TRACING_ON,
        csrf_token=csrf_token(),
        research_formats=RESEARCH_FORMATS,
        source_focus_labels=SOURCE_FOCUS_LABELS,
    )


# ── Auth API ──────────────────────────────────────────────────────────────────
@app.route("/auth/login", methods=["POST"])
def auth_login():
    data = request.get_json(force=True)
    try:
        user = authenticate_user(data.get("email", ""), data.get("password", ""))
        session["user"] = user
        return jsonify({"ok": True, "user": user})
    except InvalidCredentialsError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@app.route("/auth/signup", methods=["POST"])
def auth_signup():
    data = request.get_json(force=True)
    if data.get("password") != data.get("password2"):
        return jsonify({"ok": False, "error": "Passwords do not match."}), 400
    try:
        user = create_user(data.get("username", ""), data.get("email", ""), data.get("password", ""))
        session["user"] = user
        return jsonify({"ok": True, "user": user})
    except (EmailTakenError, ValueError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@app.route("/auth/logout", methods=["POST"])
def auth_logout():
    session.clear()
    return jsonify({"ok": True})


# ── History API ───────────────────────────────────────────────────────────────
@app.route("/api/history")
@login_required
def api_history():
    user = current_user()
    entries = get_history_for_user(user["id"])
    scored = [e["score"] for e in entries if e.get("score") is not None]
    avg_score = round(sum(scored) / len(scored), 1) if scored else None
    return jsonify({
        "entries": [
            {
                "id": e["id"], "topic": e["topic"], "score": e.get("score"),
                "revisions": e.get("revisions", 0), "created_at": e.get("created_at"),
            }
            for e in entries
        ],
        "runs": len(entries),
        "avg_score": avg_score,
        "strong_runs": sum(1 for score in scored if score >= PASS_SCORE),
    })


@app.route("/api/history/<int:entry_id>")
@login_required
def api_history_detail(entry_id):
    user = current_user()
    entries = get_history_for_user(user["id"])
    entry = next((e for e in entries if e["id"] == entry_id), None)
    if not entry:
        return jsonify({"error": "Not found"}), 404
    state = entry["state"]
    return jsonify({
        "topic": entry["topic"],
        "state": state,
        "frame": pipeline_frame(state, running=False),
        "score_history": state.get("_score_history") or ([state["score"]] if state.get("score") is not None else []),
    })


@app.route("/api/history/<int:entry_id>/delete", methods=["POST"])
@login_required
def api_history_delete(entry_id):
    user = current_user()
    delete_history_entry(entry_id, user["id"])
    return jsonify({"ok": True})


@app.route("/api/history/clear", methods=["POST"])
@login_required
def api_history_clear():
    user = current_user()
    clear_history_for_user(user["id"])
    return jsonify({"ok": True})


# ── Pipeline run (Server-Sent Events) ─────────────────────────────────────────
@app.route("/api/run/stream")
@login_required
def api_run_stream():
    topic = (request.args.get("topic") or "").strip()
    report_format = request.args.get("format", "overview")
    source_focus = request.args.get("sources", "balanced")
    user = current_user()

    def generate():
        if not topic:
            yield sse_event("error", {"message": "Please enter a research topic first."})
            return
        if len(topic) > TOPIC_MAX_LENGTH:
            yield sse_event("error", {"message": f"Topic must be {TOPIC_MAX_LENGTH} characters or fewer."})
            return
        if report_format not in RESEARCH_FORMATS:
            yield sse_event("error", {"message": "Please choose a valid report format."})
            return
        if source_focus not in SOURCE_FOCUS_HINTS:
            yield sse_event("error", {"message": "Please choose a valid source preference."})
            return

        score_history = []
        last_revision_seen = -1
        last_state = {}

        try:
            for step_state in research_graph.stream(
                {
                    "topic": topic,
                    "report_format": report_format,
                    "source_focus": source_focus,
                    "revision_count": 0,
                },
                stream_mode="values",
            ):
                last_state = step_state
                frame = pipeline_frame(step_state, running=True)
                yield sse_event("progress", {"state": step_state, "frame": frame})

                rev = step_state.get("revision_count", 0)
                if step_state.get("score") is not None and rev != last_revision_seen:
                    score_history.append(step_state.get("score"))
                    last_revision_seen = rev

            last_state["_score_history"] = score_history
            save_history_entry(
                user_id=user["id"],
                topic=topic,
                score=last_state.get("score"),
                revisions=last_state.get("revision_count", 0),
                state=dict(last_state),
            )
            yield sse_event("done", {
                "state": last_state,
                "frame": pipeline_frame(last_state, running=False),
                "score_history": score_history,
            })

        except Exception as exc:  # noqa: BLE001
            pre_failure_statuses = compute_statuses(last_state, running=True)
            failed_key = next(
                (m["key"] for m in STEP_META if pre_failure_statuses.get(m["key"]) == "running"),
                None,
            )
            if failed_key:
                last_state["_failed_step"] = failed_key
            yield sse_event("failed", {
                "state": last_state,
                "frame": pipeline_frame(last_state, running=False),
                "message": f"Pipeline failed: {type(exc).__name__}: {exc}",
            })

    return Response(generate(), mimetype="text/event-stream", headers={
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
    })


# ── Downloads ─────────────────────────────────────────────────────────────────
@app.route("/api/download/<fmt>", methods=["POST"])
@login_required
def api_download(fmt):
    data = request.get_json(force=True)
    topic = data.get("topic", "Research Report")
    report = data.get("report", "")
    stamp = int(time.time())

    if fmt == "md":
        buf = io.BytesIO(report.encode("utf-8"))
        return send_file(buf, mimetype="text/markdown", as_attachment=True,
                          download_name=f"research_report_{stamp}.md")
    if fmt == "pdf":
        pdf_bytes = to_pdf_bytes(topic, report)
        return send_file(io.BytesIO(pdf_bytes), mimetype="application/pdf", as_attachment=True,
                          download_name=f"research_report_{stamp}.pdf")
    if fmt == "docx":
        docx_bytes = to_docx_bytes(topic, report)
        return send_file(
            io.BytesIO(docx_bytes),
            mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            as_attachment=True, download_name=f"research_report_{stamp}.docx",
        )
    return jsonify({"error": "Unknown format"}), 400


if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG", "").lower() in {"1", "true", "yes"}, port=5000)
