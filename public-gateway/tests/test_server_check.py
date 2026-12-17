"""Sunucu eklenirken / 'Test et' ile bağlantının gerçekten doğrulanması."""

import pytest
from fastapi.testclient import TestClient

import access
import connections
import main
import storage
from panel import login_as
from creds import PASSWORD, WRONG_PASSWORD


@pytest.fixture
def cockpit():
    from fake_cockpit import LiveFakeCockpit

    live = LiveFakeCockpit().start()
    yield live
    live.stop()


@pytest.fixture
def client(monkeypatch, servers_file):
    monkeypatch.setattr(access.authenticator, "allowed_users", {"admin"})
    c = TestClient(main.app)
    login_as(c, "admin")
    return c


DEBIAN = {"id": "debian", "name": "Debian GNU/Linux", "version": "12", "package_manager": "apt",
          "firewall": "ufw", "selinux": False, "apparmor": True}


def spawned(cockpit):
    return [m["spawn"] for m in cockpit.fake.opened]


def test_save_stores_detected_distro_and_panel_shows_it(client, cockpit):
    assert client.post("/servers", data=form(cockpit.url), follow_redirects=False).status_code == 303
    assert storage.load_servers()["srv"]["distro"] == DEBIAN
    page = client.get("/").text
    assert "<td>Debian GNU/Linux</td><td>12</td>" in page


def test_skip_check_leaves_distro_unknown(client, cockpit):
    client.post("/servers", data=form(cockpit.url, skip_check="on"), follow_redirects=False)
    assert "distro" not in storage.load_servers()["srv"]
    assert "distribution not detected yet" in client.get("/").text
    assert spawned(cockpit) == []


def test_test_button_refreshes_distro(client, cockpit):
    client.post("/servers", data=form(cockpit.url), follow_redirects=False)
    servers = storage.load_servers()
    servers["srv"]["distro"] = {"id": "old", "name": "Old", "package_manager": None}
    storage.save_servers(servers)
    client.post("/servers/srv/test", follow_redirects=False)
    assert storage.load_servers()["srv"]["distro"] == DEBIAN


def form(cockpit_url, password=PASSWORD, **extra):
    data = {"name": "srv", "host": "127.0.0.1", "port": "22", "cockpit_url": cockpit_url,
            "cockpit_user": "admin", "cockpit_password": password}
    data.update(extra)
    return data


class SSHConn:
    def get_server_host_key(self):
        return None

    async def run(self, command, check=False):
        class R:
            exit_status, stdout, stderr = 0, "", ""
        return R()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def test_save_with_correct_cockpit_credentials(cockpit, client):
    resp = client.post("/servers", data=form(cockpit.url), follow_redirects=False)
    assert "alert-success" in client.get(resp.headers["location"]).text
    cfg = storage.load_servers()["srv"]
    assert cfg["last_check"]["ok"] is True
    assert cfg["last_check"]["via"] == "cockpit"
    # Gerçekten komut çalıştırıldı
    assert ["whoami"] in spawned(cockpit)
    assert "✓" in client.get("/").text


def test_wrong_cockpit_password_is_not_saved(cockpit, client, ssh_dirs):
    resp = client.post("/servers", data=form(cockpit.url, password=WRONG_PASSWORD), follow_redirects=False)
    page = client.get(resp.headers["location"]).text
    assert "alert-danger" in page
    assert "was not saved" in page
    assert "login rejected" in page
    assert storage.load_servers() == {}


def test_unreachable_cockpit_is_not_saved(client, ssh_dirs):
    resp = client.post("/servers", data=form("http://127.0.0.1:1"), follow_redirects=False)
    page = client.get(resp.headers["location"]).text
    assert "alert-danger" in page
    assert "Could not connect" in page
    assert storage.load_servers() == {}


def test_skip_check_clears_previous_status(cockpit, client, servers_file):
    servers_file({"srv": {"name": "srv", "host": "127.0.0.1", "last_check": {"ok": True, "message": "eski", "at": "x"}}})
    client.post("/servers", data=form(cockpit.url, password=WRONG_PASSWORD, skip_check="on"))
    assert "last_check" not in storage.load_servers()["srv"]


def test_skip_check_saves_without_connecting(cockpit, client):
    resp = client.post("/servers", data=form(cockpit.url, password=WRONG_PASSWORD, skip_check="on"),
                       follow_redirects=False)
    assert "alert-success" in client.get(resp.headers["location"]).text
    assert "srv" in storage.load_servers()
    assert cockpit.fake.logins == []
    assert "Not tested" in client.get("/").text


def test_ssh_only_server_checked_over_ssh(client, monkeypatch, ssh_dirs):
    ssh_dirs("root")
    seen = []

    def connect(host, **kw):
        seen.append(kw)
        return SSHConn()

    monkeypatch.setattr(connections.asyncssh, "connect", connect)
    resp = client.post("/servers", data={"name": "srv", "host": "10.0.0.1", "port": "22"}, follow_redirects=False)
    assert "alert-success" in client.get(resp.headers["location"]).text
    assert storage.load_servers()["srv"]["last_check"]["via"] == "ssh"
    # Bağlantı kurulumu da zaman aşımıyla sınırlı
    assert seen[0]["connect_timeout"] == connections.CHECK_TIMEOUT


def test_ssh_only_server_unreachable(client, monkeypatch, ssh_dirs):
    ssh_dirs("root")

    def refuse(host, **kw):
        raise OSError("Connection refused")

    monkeypatch.setattr(connections.asyncssh, "connect", refuse)
    resp = client.post("/servers", data={"name": "srv", "host": "10.0.0.1", "port": "22"}, follow_redirects=False)
    assert "Connection refused" in client.get(resp.headers["location"]).text
    assert storage.load_servers() == {}


def test_test_button_updates_status(cockpit, client, servers_file, ssh_dirs):
    servers_file({"srv": {"name": "srv", "host": "127.0.0.1", "cockpit_url": cockpit.url,
                          "cockpit_user": "admin", "cockpit_password": storage.encrypt_secret(WRONG_PASSWORD)}})
    resp = client.post("/servers/srv/test", follow_redirects=False)
    assert "alert-danger" in client.get(resp.headers["location"]).text
    assert storage.load_servers()["srv"]["last_check"]["ok"] is False
    assert "✗" in client.get("/").text

    cfg = storage.load_servers()
    cfg["srv"]["cockpit_password"] = storage.encrypt_secret(PASSWORD)
    servers_file(cfg)
    resp = client.post("/servers/srv/test", follow_redirects=False)
    assert "alert-success" in client.get(resp.headers["location"]).text
    assert storage.load_servers()["srv"]["last_check"]["ok"] is True


def test_test_button_requires_login(servers_file):
    assert TestClient(main.app).post("/servers/srv/test").status_code == 403


def test_cockpit_down_but_ssh_works_is_warning(client, monkeypatch, servers_file, ssh_dirs):
    # Cockpit portu kapalı, SSH yedeği çalışıyor: MCP araçları gibi test de bağlanabilmeli
    ssh_dirs("root")
    monkeypatch.setattr(connections.asyncssh, "connect", lambda host, **kw: SSHConn())
    servers_file({"srv": {"name": "srv", "host": "127.0.0.1", "cockpit_url": "https://127.0.0.1:1",
                          "cockpit_user": "admin", "cockpit_password": storage.encrypt_secret(PASSWORD)}})
    client.post("/servers/srv/test", follow_redirects=False)
    check = storage.load_servers()["srv"]["last_check"]
    assert check["ok"] is True and check["warning"] is True and check["via"] == "ssh"
    assert "Connected with the SSH fallback" in check["message"]
    # Boş hata mesajı yerine sebep yazılır
    assert not check["message"].rstrip().endswith("):")
    assert "⚠" in client.get("/").text


def test_panel_detects_existing_windows_server(client, cockpit):
    cockpit.fake.windows = True
    client.post("/servers", data=form(cockpit.url, skip_check="1"), follow_redirects=False)
    for _ in range(2):
        client.post("/servers/srv/test", follow_redirects=False)
        cfg = storage.load_servers()["srv"]
        assert cfg["last_check"]["ok"]
        assert cfg["platform"] == "windows"
        assert cfg["distro"]["id"] == "windows"
    assert [cmd[0] for cmd in spawned(cockpit)] == ["whoami"] + ["powershell.exe"] * 4


def test_panel_explicit_windows_uses_only_powershell(client, cockpit):
    client.post("/servers", data=form(cockpit.url, platform="windows"), follow_redirects=False)
    client.post("/servers/srv/test", follow_redirects=False)
    assert storage.load_servers()["srv"]["last_check"]["ok"]
    assert [cmd[0] for cmd in spawned(cockpit)] == ["powershell.exe"] * 4
