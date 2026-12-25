import pytest

from app import app, pipeline_frame


@pytest.fixture(autouse=True)
def app_context(test_environment, monkeypatch):
    monkeypatch.setenv("RESEARCH_DB_PATH", str(test_environment / "app-test.db"))
    app.config.update(TESTING=True)
    yield


def test_login_page_is_public_and_sets_csrf_cookie():
    client = app.test_client()
    response = client.get("/login")
    assert response.status_code == 200
    assert b'name="csrf-token"' in response.data


def test_mutating_route_requires_csrf_token():
    client = app.test_client()
    response = client.post("/auth/logout")
    assert response.status_code == 403
    assert response.get_json()["error"] == "Invalid or missing CSRF token"


def test_mutating_route_accepts_session_csrf_token():
    client = app.test_client()
    client.get("/login")

    with client.session_transaction() as session:
        token = session["_csrf_token"]

    response = client.post("/auth/logout", headers={"X-CSRF-Token": token})
    assert response.status_code == 200
    assert response.get_json()["ok"] is True


def test_history_route_requires_authentication():
    client = app.test_client()
    response = client.get("/api/history")
    assert response.status_code == 401


def test_dashboard_renders_research_controls_and_sidebar(monkeypatch):
    monkeypatch.setattr("app.get_history_for_user", lambda user_id: [])
    client = app.test_client()
    with client.session_transaction() as session:
        session["user"] = {"id": 1, "username": "Test", "email": "test@example.com"}

    response = client.get("/")
    page = response.get_data(as_text=True)
    assert response.status_code == 200
    assert 'id="report-format"' in page
    assert 'id="source-focus"' in page
    assert 'id="run-overview"' in page
    assert 'id="overview-source-count"' in page
    assert "Saved research" in page
    assert "Strong reports" in page


def test_pipeline_frame_includes_stage_timings():
    frame = pipeline_frame({"stage_timings": {"search": 1.25}}, running=True)

    assert frame["stage_timings"] == {"search": 1.25}


def test_run_stream_rejects_unknown_research_preferences():
    client = app.test_client()
    with client.session_transaction() as session:
        session["user"] = {"id": 1, "username": "Test", "email": "test@example.com"}

    response = client.get("/api/run/stream?topic=AI&format=unknown")
    assert "valid report format" in response.get_data(as_text=True)

    response = client.get("/api/run/stream?topic=AI&sources=unknown")
    assert "valid source preference" in response.get_data(as_text=True)
