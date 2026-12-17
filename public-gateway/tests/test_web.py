from fastapi.testclient import TestClient

import connections
import settings
import access
import main
import storage


def test_index_requires_login():
    client = TestClient(main.app)
    resp = client.get("/")
    assert resp.status_code == 200
    assert 'action="/login"' in resp.text
    assert "Google" not in resp.text
    assert "Welcome" not in resp.text


def test_logout_redirects():
    client = TestClient(main.app)
    resp = client.post("/logout", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/"


def test_sse_rejects_missing_token(monkeypatch):
    monkeypatch.setattr(settings, "MCP_API_KEY", "xxx")
    client = TestClient(main.app)
    assert client.get("/sse").status_code == 401


def test_sse_rejects_wrong_token(monkeypatch):
    monkeypatch.setattr(settings, "MCP_API_KEY", "xxx")
    client = TestClient(main.app)
    assert client.get("/sse?token=yyy").status_code == 401
    assert client.get("/sse", headers={"Authorization": "Bearer yyy"}).status_code == 401


def test_messages_endpoint_does_not_redirect():
    # /messages/ (sonda slash) doğrudan handler'a ulaşmalı, 307 yönlendirmesi olmamalı
    client = TestClient(main.app)
    resp = client.post("/messages/?session_id=gecersiz", json={}, follow_redirects=False)
    assert resp.status_code == 400


# --- Sunucu yönetim paneli ---

import pytest  # noqa: E402

from creds import PASSWORD  # noqa: E402
from panel import login_as  # noqa: E402


@pytest.fixture
def admin_client(monkeypatch, servers_file):
    monkeypatch.setattr(access.authenticator, "allowed_users", {"admin"})

    async def always_ok(cfg):
        return {"ok": True, "via": "cockpit", "message": "Cockpit bağlantısı başarılı.", "at": "2026-10-07 10:00:00"}

    # Bu testler form/kayıt mantığını sınar; gerçek bağlantı denemesi test_server_check.py'de
    async def inventory(cfg):
        return {"component": "Cockpit.Windows.Ws", "version": "1.2.3", "state": "Running",
                "service": "cockpit-ws", "checked_at": "2026-10-07", "connection": {"via": "cockpit"}}

    monkeypatch.setattr(connections, "get_cockpit_info", inventory)
    monkeypatch.setattr(connections, "check_server", always_ok)
    client = TestClient(main.app)
    login_as(client, "admin")
    return client


def add_form(**overrides):
    form = {"name": "prod", "host": "192.168.0.98", "port": "22",
            "cockpit_user": "bmericc", "cockpit_password": PASSWORD}
    form.update(overrides)
    return form


def test_panel_redirects_to_login_without_session(servers_file):
    resp = TestClient(main.app).get("/", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/login"


def test_panel_rejects_user_not_in_allowed_users(monkeypatch, servers_file):
    monkeypatch.setattr(access.authenticator, "allowed_users", {"admin"})
    client = TestClient(main.app)
    login_as(client, "baskasi")
    assert client.get("/", follow_redirects=False).status_code == 303
    assert client.post("/servers", data=add_form(), follow_redirects=False).status_code == 403
    assert storage.load_servers() == {}


def test_nobody_is_allowed_when_allowed_users_empty(monkeypatch, servers_file):
    monkeypatch.setattr(access.authenticator, "allowed_users", set())
    client = TestClient(main.app)
    login_as(client, "bmericc")
    assert 'action="/login"' in client.get("/").text


def test_add_server_encrypts_password(admin_client):
    resp = admin_client.post("/servers", data=add_form(), follow_redirects=False)
    assert resp.status_code == 303
    cfg = storage.load_servers()["prod"]
    assert cfg["cockpit_user"] == "bmericc"
    assert cfg["cockpit_password"] != PASSWORD
    assert storage.decrypt_secret(cfg["cockpit_password"]) == PASSWORD
    page = admin_client.get("/").text
    assert "prod" in page and "bmericc" in page
    assert PASSWORD not in page


def test_update_keeps_password_when_blank(admin_client):
    admin_client.post("/servers", data=add_form())
    admin_client.post("/servers", data=add_form(cockpit_password="", host="10.0.0.1"))
    cfg = storage.load_servers()["prod"]
    assert cfg["host"] == "10.0.0.1"
    assert storage.decrypt_secret(cfg["cockpit_password"]) == PASSWORD


def test_cockpit_user_requires_password(admin_client):
    resp = admin_client.post("/servers", data=add_form(cockpit_password=""), follow_redirects=False)
    assert "alert-danger" in admin_client.get(resp.headers["location"]).text
    assert storage.load_servers() == {}


def test_ssh_only_server(admin_client):
    admin_client.post("/servers", data=add_form(cockpit_user="", cockpit_password="", user="root"))
    cfg = storage.load_servers()["prod"]
    assert "cockpit_user" not in cfg and "cockpit_password" not in cfg
    assert cfg["user"] == "root"


@pytest.mark.parametrize("field,value", [
    ("name", "kötü ad"), ("host", "a b"), ("port", "70000"), ("cockpit_url", "javascript:alert(1)"),
])
def test_add_server_validation(admin_client, field, value):
    resp = admin_client.post("/servers", data=add_form(**{field: value}), follow_redirects=False)
    assert "alert-danger" in admin_client.get(resp.headers["location"]).text
    assert storage.load_servers() == {}


def test_page_escapes_html(admin_client, servers_file):
    servers_file({"x": {"name": "x", "host": "h", "cockpit_user": "<script>alert(1)</script>"}})
    page = admin_client.get("/").text
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;" in page


def test_delete_server(admin_client):
    admin_client.post("/servers", data=add_form())
    resp = admin_client.post("/servers/prod/delete", follow_redirects=False)
    assert resp.status_code == 303
    assert storage.load_servers() == {}


def test_panel_sections_have_separate_pages(admin_client):
    servers = admin_client.get("/").text
    assert 'href="/servers/new"' in servers
    assert 'href="/ssh-keys"' in servers
    assert 'action="/servers"' not in servers
    assert 'action="/ssh-keys"' not in servers

    form = admin_client.get("/servers/new").text
    assert 'action="/servers"' in form
    assert 'action="/ssh-keys"' not in form

    keys = admin_client.get("/ssh-keys").text
    assert 'action="/ssh-keys"' in keys
    assert 'action="/servers"' not in keys


def test_theme_toggle_is_available_on_panel_and_login(admin_client):
    panel = admin_client.get("/", headers={"Accept-Language": "tr"}).text
    assert 'id="theme-toggle"' in panel
    assert 'data-light-label="Açık mod"' in panel
    assert 'data-dark-label="Koyu mod"' in panel
    assert 'prefers-color-scheme: dark' in panel
    assert "localStorage.setItem('cockpit-theme', next)" in panel

    login = TestClient(main.app).get("/login").text
    assert 'id="theme-toggle"' in login
    assert 'class="auth-shell"' in login
    assert 'for="username"' in login
    assert 'for="password"' in login


def test_server_list_is_paginated(admin_client, servers_file):
    servers_file({f"server-{i:02}": {"name": f"server-{i:02}", "host": "example.test"} for i in range(25)})
    first = admin_client.get("/").text
    second = admin_client.get("/?page=2").text
    assert "server-00" in first and "server-24" not in first
    assert "server-24" in second and "server-00" not in second
    assert 'href="/?page=2"' in first


def test_windows_server_requires_cockpit(admin_client):
    form = admin_client.get("/servers/new").text
    assert 'value="linux">Linux</option>' in form
    assert 'value="windows">Windows</option>' in form
    admin_client.post("/servers", data=add_form(platform="windows", cockpit_user="", skip_check="1"))
    assert storage.load_servers() == {}
    admin_client.post("/servers", data=add_form(platform="windows"))
    cfg = storage.load_servers()["prod"]
    assert cfg["platform"] == "windows"
    assert cfg["distro"]["name"] == "Windows"
    assert not connections.needs_distro(cfg)
    assert "connection" not in cfg["cockpit_info"]
    assert "Cockpit.Windows.Ws 1.2.3" in admin_client.get("/").text


def test_messages_are_flashed_not_put_in_the_url(admin_client):
    resp = admin_client.post("/servers", data=add_form(host="a b"), follow_redirects=False)
    assert resp.headers["location"] == "/servers/new"
    first = admin_client.get("/servers/new").text
    assert "Invalid host" in first and "alert-danger" in first
    # Tek kullanımlık: yenilenince kaybolur
    assert "Invalid host" not in admin_client.get("/servers/new").text


def test_forged_message_in_url_is_ignored(admin_client):
    page = admin_client.get("/?error=Your+password+expired&info=Call+555").text
    assert "Your password expired" not in page and "Call 555" not in page
