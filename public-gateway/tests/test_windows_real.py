"""Optional read-only integration test against cockpit-for-windows."""
import os

import pytest

import cockpit_client
import connections
import windows_tools


@pytest.mark.anyio
@pytest.mark.skipif(not os.getenv("COCKPIT_WINDOWS_TEST_URL"), reason="COCKPIT_WINDOWS_TEST_URL")
async def test_windows_server_info():
    async with cockpit_client.CockpitSession(
        os.environ["COCKPIT_WINDOWS_TEST_URL"],
        os.environ["COCKPIT_WINDOWS_TEST_USER"],
        os.environ["COCKPIT_WINDOWS_TEST_PASSWORD"],
        verify_tls=True,
    ) as session:
        run = connections.make_cockpit_runner(session, windows=True)
        info = await windows_tools.execute(run, windows_tools.query("server_info", {}))
        assert info["hostname"] and info["version"]
        assert "Windows" in info["os"]
