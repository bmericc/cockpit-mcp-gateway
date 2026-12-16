import pytest

import fleet_tools
import windows_tools


def test_process_order_and_limit():
    script = windows_tools.query("top_processes", {"sort_by": "mem", "limit": 999})
    assert "Sort-Object rss_kb -Descending | Select-Object -First 50" in script
    with pytest.raises(fleet_tools.ToolInputError):
        windows_tools.query("top_processes", {"sort_by": "cpu; exit"})


def test_update_classification():
    assert "CategoryIDs" not in windows_tools.query("available_updates", {})
    assert "CategoryIDs contains" in windows_tools.query("available_updates", {"security_only": True})


def test_event_filters_are_data():
    value = "’ ; Write-Output 123; #"
    script = windows_tools.query("read_logs", {
        "unit": value, "grep": value, "priority": "err", "since": "2 hours ago", "lines": 5000,
    })
    assert value not in script
    assert "1..2" in script and "Addhours(-2)" in script and "-First 1000" in script
    for args in ({"grep": "x" * 201}, {"since": "bad date"}, {"priority": "oops"}):
        with pytest.raises(fleet_tools.ToolInputError):
            windows_tools.query("read_logs", args)
