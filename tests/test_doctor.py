"""Tests for read-only CATIA V5 host capability doctor across OS/COM states."""

from __future__ import annotations

import pytest

from catia_automation.doctor import (
    CO_E_CLASSSTRING,
    MK_E_UNAVAILABLE,
    _has_module,
    format_hresult,
    run_doctor,
)

pytestmark = pytest.mark.offline


def test_format_hresult() -> None:
    assert format_hresult(CO_E_CLASSSTRING) == "0x800401F3"
    assert format_hresult(MK_E_UNAVAILABLE) == "0x800401E3"


def test_doctor_blocked_when_progid_unregistered() -> None:
    report = run_doctor(
        _platform_name="Windows",
        _registry_probe={
            "checked": True,
            "hkcr_clsid": None,
            "hklm_clsid": None,
            "dassault_systemes_keys": [],
            "local_server32": None,
        },
        _com_probe={
            "pywin32_available": True,
            "attempted": True,
            "connected": False,
            "hresult": CO_E_CLASSSTRING,
            "hresult_hex": "0x800401F3",
            "error": "Invalid class string",
            "version": None,
            "caption": None,
        },
    )
    assert report.software == "catia"
    assert report.available is False
    assert report.status == "BLOCKED"
    assert "0x800401F3" in (report.blocking_reason or "")
    assert "live_com_execution" not in report.capabilities
    assert "mock_com_simulation" in report.capabilities


def test_doctor_degraded_when_registered_but_not_running() -> None:
    report = run_doctor(
        _platform_name="Windows",
        _registry_probe={
            "checked": True,
            "hkcr_clsid": "{12345678-0000-0000-0000-000000000000}",
            "hklm_clsid": None,
            "dassault_systemes_keys": ["B20"],
            "local_server32": r"C:\Program Files\Dassault Systemes\B20\win_b64\code\bin\CNEXT.exe",
        },
        _com_probe={
            "pywin32_available": True,
            "attempted": True,
            "connected": False,
            "hresult": MK_E_UNAVAILABLE,
            "hresult_hex": "0x800401E3",
            "error": "Operation unavailable",
            "version": None,
            "caption": None,
        },
    )
    assert report.available is False
    assert report.status == "DEGRADED"
    assert report.executable is not None


def test_doctor_available_when_com_connected() -> None:
    report = run_doctor(
        _platform_name="Windows",
        _registry_probe={
            "checked": True,
            "hkcr_clsid": "{12345678-0000-0000-0000-000000000000}",
            "hklm_clsid": None,
            "dassault_systemes_keys": ["B20"],
            "local_server32": r"C:\Program Files\Dassault Systemes\B20\win_b64\code\bin\CNEXT.exe",
        },
        _com_probe={
            "pywin32_available": True,
            "attempted": True,
            "connected": True,
            "hresult": 0,
            "hresult_hex": "0x00000000",
            "error": None,
            "version": "V5R20SP6",
            "caption": "CATIA V5",
        },
    )
    assert report.available is True
    assert report.status == "AVAILABLE"
    assert report.version == "V5R20SP6"
    assert "live_com_execution" in report.capabilities


def test_doctor_offline_only_on_linux() -> None:
    report = run_doctor(_platform_name="Linux")
    assert report.available is False
    assert report.status == "OFFLINE_ONLY"
    assert report.platform_info["os"] == "Linux"


def test_has_module_handles_missing_parent_package() -> None:
    assert _has_module("nonexistent_parent_pkg_xyz.submodule") is False
    assert _has_module("json") is True
