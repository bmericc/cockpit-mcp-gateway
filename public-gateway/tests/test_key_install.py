"""Panelden bir sunucuya ortak SSH anahtarını tek tıkla ekleme."""
import subprocess
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient

import access
import connections
import fleet_tools
import main
import storage
from panel import login_as


@pytest.fixture
def client(monkeypatch, servers_file):
    monkeypatch.setattr(access.authenticator, "allowed_users", {"admin"})
    return login_as(TestClient(main.app), "admin")


@pytest.fixture
def local_runner(monkeypatch, tmp_path):
    """open_runner yerine betiği gerçekten (geçici HOME ile) çalıştırır."""
    calls = []
    home = tmp_path / "home"
    home.mkdir()

    @asynccontextmanager
    async def fake_open_runner(cfg):
        async def run(script, privileged=False, timeout=60):
            calls.append(script)
            p = subprocess.run(["sh", "-c", script], capture_output=True, text=True, env={"HOME": str(home), "PATH": "/usr/bin:/bin"})
            return fleet_tools.CommandResult("tester", p.returncode, p.stdout, p.stderr, "ssh")
        yield run, {"via": "ssh", "user": "tester"}

    monkeypatch.setattr(connections, "open_runner", fake_open_runner)
    return home, calls


JSON_HEADERS = {"Accept": "application/json"}


def two_servers(servers_file):
    servers_file({
        "a": {"name": "a", "host": "10.0.0.1"},
        "b": {"name": "b", "host": "10.0.0.2"},
        "win": {"name": "win", "host": "10.0.0.3", "platform": "windows"},
    })


def test_page_has_modal_with_linux_servers_only(client, servers_file):
    two_servers(servers_file)
    client.post("/ssh-keys/generate", data={"name": "ortak"})
    page = client.get("/ssh-keys").text
    assert 'data-bs-target="#keymodal-ortak"' in page
    assert "data-server='a'" in page and "data-server='b'" in page
    assert "data-server='win'" not in page  # Windows'ta SSH yok


def test_install_adds_key_once(client, servers_file, local_runner):
    home, calls = local_runner
    two_servers(servers_file)
    client.post("/ssh-keys/generate", data={"name": "ortak"})
    entry = storage.load_shared_keys()["ortak"]

    resp = client.post("/ssh-keys/ortak/install/a", headers=JSON_HEADERS)
    assert resp.json() == {"ok": True, "state": "added"}
    authorized = home / ".ssh" / "authorized_keys"
    assert authorized.read_text() == entry["public"] + "\n"
    assert oct(authorized.stat().st_mode & 0o777) == "0o600"
    assert oct((home / ".ssh").stat().st_mode & 0o777) == "0o700"
    assert storage.load_servers()["a"]["ssh_keys_installed"] == [entry["fingerprint"]]

    # Tekrar eklemek dosyayı çoğaltmaz
    assert client.post("/ssh-keys/ortak/install/a", headers=JSON_HEADERS).json() == {"ok": True, "state": "present"}
    assert authorized.read_text().count(entry["public"]) == 1

    page = client.get("/ssh-keys").text
    assert "data-server='a' data-state='present'" in page
    assert "data-server='b' data-state='unknown'" in page


def test_install_without_json_redirects_with_flash(client, servers_file, local_runner):
    two_servers(servers_file)
    client.post("/ssh-keys/generate", data={"name": "ortak"})
    resp = client.post("/ssh-keys/ortak/install/a", follow_redirects=False)
    assert resp.headers["location"] == "/ssh-keys"
    assert "alert-success" in client.get("/ssh-keys").text


def test_check_finds_key_that_was_added_outside_the_panel(client, servers_file, local_runner):
    """Panelin kaydında olmayan ama sunucuda zaten bulunan anahtar 'yok' sayılmamalı."""
    home, _ = local_runner
    two_servers(servers_file)
    client.post("/ssh-keys/generate", data={"name": "ortak"})
    entry = storage.load_shared_keys()["ortak"]
    (home / ".ssh").mkdir()
    # Başka yorum ve seçeneklerle eklenmiş aynı anahtar
    kind, blob = entry["public"].split()[:2]
    (home / ".ssh" / "authorized_keys").write_text(f'no-pty {kind} {blob} elle-eklendi\n')

    assert "ssh_keys_installed" not in storage.load_servers()["a"]
    resp = client.post("/ssh-keys/ortak/check/a", headers=JSON_HEADERS)
    assert resp.json() == {"ok": True, "state": "present"}
    assert storage.load_servers()["a"]["ssh_keys_installed"] == [entry["fingerprint"]]
    # Kurulum da aynı anahtarı ikinci kez yazmaz
    assert client.post("/ssh-keys/ortak/install/a", headers=JSON_HEADERS).json()["state"] == "present"
    assert (home / ".ssh" / "authorized_keys").read_text().count(blob) == 1


def test_check_reports_missing_and_forgets_stale_record(client, servers_file, local_runner):
    home, _ = local_runner
    two_servers(servers_file)
    client.post("/ssh-keys/generate", data={"name": "ortak"})
    client.post("/ssh-keys/ortak/install/a", headers=JSON_HEADERS)
    (home / ".ssh" / "authorized_keys").write_text("")  # anahtar sunucudan silinmiş
    assert client.post("/ssh-keys/ortak/check/a", headers=JSON_HEADERS).json() == {"ok": True, "state": "missing"}
    assert storage.load_servers()["a"]["ssh_keys_installed"] == []


def test_check_changes_nothing_on_the_server(client, servers_file, local_runner):
    home, _ = local_runner
    two_servers(servers_file)
    client.post("/ssh-keys/generate", data={"name": "ortak"})
    client.post("/ssh-keys/ortak/check/a", headers=JSON_HEADERS)
    assert not (home / ".ssh").exists()


def test_install_keeps_existing_authorized_keys(client, servers_file, local_runner):
    home, _ = local_runner
    (home / ".ssh").mkdir()
    (home / ".ssh" / "authorized_keys").write_text("ssh-rsa AAAAold old@box")  # sonda satır sonu yok
    two_servers(servers_file)
    client.post("/ssh-keys/generate", data={"name": "ortak"})
    client.post("/ssh-keys/ortak/install/a", headers=JSON_HEADERS)
    lines = (home / ".ssh" / "authorized_keys").read_text().splitlines()
    assert lines[0] == "ssh-rsa AAAAold old@box"
    assert lines[1] == storage.load_shared_keys()["ortak"]["public"]


def test_install_failure_is_reported_and_not_recorded(client, servers_file, monkeypatch):
    two_servers(servers_file)
    client.post("/ssh-keys/generate", data={"name": "ortak"})

    @asynccontextmanager
    async def broken(cfg):
        raise connections.SSHError("no route")
        yield

    monkeypatch.setattr(connections, "open_runner", broken)
    resp = client.post("/ssh-keys/ortak/install/a", follow_redirects=False)
    assert "no route" in client.get(resp.headers["location"]).text
    assert "ssh_keys_installed" not in storage.load_servers()["a"]
    assert client.post("/ssh-keys/ortak/install/a", headers=JSON_HEADERS).json() == {"ok": False, "message": "no route"}
    assert client.post("/ssh-keys/ortak/check/a", headers=JSON_HEADERS).json() == {"ok": False, "message": "no route"}


def test_install_unknown_key_server_and_windows(client, servers_file, local_runner):
    two_servers(servers_file)
    client.post("/ssh-keys/generate", data={"name": "ortak"})
    for url in ("/ssh-keys/yok/install/a", "/ssh-keys/ortak/install/yok", "/ssh-keys/ortak/install/win"):
        assert "alert-danger" in client.get(client.post(url, follow_redirects=False).headers["location"]).text
    assert local_runner[1] == []


def test_deleted_and_recreated_key_is_offered_again(client, servers_file, local_runner):
    two_servers(servers_file)
    client.post("/ssh-keys/generate", data={"name": "ortak"})
    client.post("/ssh-keys/ortak/install/a", headers=JSON_HEADERS)
    client.post("/ssh-keys/ortak/delete")
    client.post("/ssh-keys/generate", data={"name": "ortak"})  # aynı ad, yeni anahtar
    assert "data-server='a' data-state='unknown'" in client.get("/ssh-keys").text


def test_server_update_keeps_installed_keys(client, servers_file, local_runner):
    two_servers(servers_file)
    client.post("/ssh-keys/generate", data={"name": "ortak"})
    client.post("/ssh-keys/ortak/install/a", headers=JSON_HEADERS)
    client.post("/servers", data={"name": "a", "host": "10.0.0.1", "skip_check": "1"})
    assert len(storage.load_servers()["a"]["ssh_keys_installed"]) == 1


def test_install_requires_login(servers_file):
    two_servers(servers_file)
    anonymous = TestClient(main.app)
    assert anonymous.post("/ssh-keys/x/install/a").status_code == 403
    assert anonymous.post("/ssh-keys/x/install/a", headers=JSON_HEADERS).status_code == 403
    assert anonymous.post("/ssh-keys/x/check/a", headers=JSON_HEADERS).status_code == 403


@pytest.mark.parametrize("bad", ["", "not a key", "ssh-ed25519 AAAA\nssh-rsa BBBB", "ssh-ed25519 AAAA'; rm -rf ~ #"])
@pytest.mark.anyio
async def test_invalid_public_key_rejected(bad):
    for function in (connections.install_authorized_key, connections.check_authorized_key):
        assert not (await function({"name": "a", "host": "h"}, bad))["ok"]
