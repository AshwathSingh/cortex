"""T-1.2: connecting Jira Cloud. Jira's HTTP is faked; auth and storage are real."""

import httpx
import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import text

from app.api.jira import connect_limiter, get_jira_client_builder
from app.config import settings
from app.jira.client import JiraClient, normalize_site_url
from app.main import app
from app.models import JiraConnection, Role
from app.sources.base import InvalidSourceRef
from tests.authz import sign_in_with_role
from tests.payloads import TEST_WORKSPACE_ID

URL = f"/api/workspaces/{TEST_WORKSPACE_ID}/jira"
TOKEN = "atlassian-secret-token"
BODY = {"site_url": "acme.atlassian.net/", "email": "me@acme.com", "api_token": TOKEN}


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.setattr(
        settings, "token_encryption_key", SecretStr(Fernet.generate_key().decode())
    )
    monkeypatch.setattr(settings, "token_encryption_previous_keys", None)
    connect_limiter.reset()
    yield
    app.dependency_overrides.pop(get_jira_client_builder, None)


def fake_jira(status=200, body=None, seen=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return httpx.Response(status, json=body or {"displayName": "Pat"})

    app.dependency_overrides[get_jira_client_builder] = lambda: (
        lambda site, email, token: JiraClient(
            site, email, token, transport=httpx.MockTransport(handler)
        )
    )


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("acme", None),
        ("acme.atlassian.net", "https://acme.atlassian.net"),
        (" https://Acme.atlassian.net/jira/software/projects ", "https://acme.atlassian.net"),
        ("https://acme.atlassian.net/", "https://acme.atlassian.net"),
        ("http://acme.atlassian.net", None),
        ("https://evil.com", None),
        ("https://acme.atlassian.net.evil.com", None),
        ("https://a.b.atlassian.net", None),
        ("https://user@acme.atlassian.net", None),
        ("https://acme.atlassian.net:8443", None),
        ("https://acme.atlassian.net:abc", None),
        ("", None),
    ],
)
def test_site_url_normalization(raw, expected):
    if expected is None:
        with pytest.raises(InvalidSourceRef):
            normalize_site_url(raw)
    else:
        assert normalize_site_url(raw) == expected


def test_valid_credentials_are_encrypted_and_never_returned(api_db):
    client, sessions = api_db
    sign_in_with_role(client, sessions, TEST_WORKSPACE_ID, Role.EDITOR)
    seen = []
    fake_jira(seen=seen)
    response = client.put(URL, json=BODY)
    assert response.status_code == 200
    assert response.json()["site_url"] == "https://acme.atlassian.net"
    assert response.json()["api_token"] == "••••"
    assert TOKEN not in response.text and TOKEN not in client.get(URL).text
    assert seen[0].url.path == "/rest/api/3/myself"
    assert seen[0].headers["authorization"].startswith("Basic ")
    with sessions() as session:
        stored = session.execute(
            text("select encrypted_api_token from jira_connections")
        ).scalar_one()
        assert stored and TOKEN not in stored
        assert session.query(JiraConnection).one().encrypted_api_token == TOKEN


def test_invalid_credentials_show_a_clear_error_and_store_nothing(api_db):
    client, sessions = api_db
    sign_in_with_role(client, sessions, TEST_WORKSPACE_ID, Role.EDITOR)
    fake_jira(status=401)
    response = client.put(URL, json=BODY)
    assert response.status_code == 400
    assert "rejected" in response.json()["detail"]
    assert client.get(URL).json() is None


def test_bad_site_url_is_422_without_calling_jira(api_db):
    client, sessions = api_db
    sign_in_with_role(client, sessions, TEST_WORKSPACE_ID, Role.EDITOR)
    seen = []
    fake_jira(seen=seen)
    assert client.put(URL, json={**BODY, "site_url": "https://evil.com"}).status_code == 422
    assert seen == []


def test_viewer_can_read_status_but_not_connect_or_disconnect(api_db):
    client, sessions = api_db
    sign_in_with_role(client, sessions, TEST_WORKSPACE_ID, Role.VIEWER)
    fake_jira()
    assert client.get(URL).status_code == 200
    assert client.put(URL, json=BODY).status_code == 403
    assert client.delete(URL).status_code == 403


def test_disconnect_deletes_the_token_and_keeps_the_row(api_db):
    client, sessions = api_db
    sign_in_with_role(client, sessions, TEST_WORKSPACE_ID, Role.EDITOR)
    fake_jira()
    client.put(URL, json=BODY)
    assert client.delete(URL).status_code == 204
    body = client.get(URL).json()
    assert body["status"] == "disconnected" and body["api_token"] is None
    with sessions() as session:
        assert session.query(JiraConnection).one().encrypted_api_token is None
    assert client.delete(URL).status_code == 404


def test_reconnecting_the_same_site_keeps_projects_and_a_new_site_resets_them(api_db):
    client, sessions = api_db
    sign_in_with_role(client, sessions, TEST_WORKSPACE_ID, Role.EDITOR)
    fake_jira()
    client.put(URL, json=BODY)
    with sessions() as session:
        row = session.query(JiraConnection).one()
        row.selected_project_keys = ["KAN"]
        session.commit()
    client.delete(URL)
    assert client.put(URL, json=BODY).json()["selected_project_keys"] == ["KAN"]
    other = {**BODY, "site_url": "other.atlassian.net"}
    assert client.put(URL, json=other).json()["selected_project_keys"] == []
    with sessions() as session:
        assert session.query(JiraConnection).count() == 1


def test_unauthenticated_and_non_member_are_rejected(api_db):
    client, sessions = api_db
    assert client.get(URL).status_code == 401
    sign_in_with_role(client, sessions, TEST_WORKSPACE_ID, None)
    assert client.get(URL).status_code == 403
