"""Read-only host capability and CATIA V5 COM registration probe."""

from __future__ import annotations

import importlib.util
import platform
import sys
from datetime import datetime, timezone
from typing import Any

from catia_automation.schemas import DoctorReport, DoctorStatus

OFFLINE_CAPABILITIES: list[str] = [
    "schema_validation",
    "analytical_geometry_validation",
    "vbs_macro_generation",
    "mock_com_simulation",
    "batch_export_planning",
    "mcp_stdio_server",
]

CO_E_CLASSSTRING = -2147221005  # 0x800401F3: Invalid class string (ProgID not registered)
MK_E_UNAVAILABLE = -2147221021  # 0x800401E3: Operation unavailable (not running)


def format_hresult(code: int) -> str:
    """Format a signed 32-bit Windows COM HRESULT as uppercase hex (e.g. 0x800401F3)."""
    return f"0x{code & 0xFFFFFFFF:08X}"


def _probe_windows_registry() -> dict[str, Any]:
    """Perform strictly read-only Windows Registry checks for CATIA V5 registration."""
    if sys.platform != "win32":
        return {
            "checked": False,
            "reason": "Non-Windows OS",
            "hkcr_clsid": None,
            "hklm_clsid": None,
            "dassault_systemes_keys": [],
            "local_server32": None,
        }

    import winreg

    def _read_default_value(root: int, subkey: str) -> str | None:
        try:
            with winreg.OpenKey(root, subkey, 0, winreg.KEY_READ) as key:
                value, _ = winreg.QueryValueEx(key, "")
                return str(value)
        except OSError:
            return None

    def _enum_subkeys(root: int, subkey: str) -> list[str]:
        names: list[str] = []
        try:
            with winreg.OpenKey(root, subkey, 0, winreg.KEY_READ) as key:
                idx = 0
                while True:
                    try:
                        names.append(winreg.EnumKey(key, idx))
                        idx += 1
                    except OSError:
                        break
        except OSError:
            return []
        return names

    hkcr_clsid = _read_default_value(winreg.HKEY_CLASSES_ROOT, r"CATIA.Application\CLSID")
    hklm_clsid = _read_default_value(
        winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Classes\CATIA.Application\CLSID"
    )
    clsid = hkcr_clsid or hklm_clsid
    local_server32: str | None = None
    if clsid:
        local_server32 = _read_default_value(
            winreg.HKEY_CLASSES_ROOT, rf"CLSID\{clsid}\LocalServer32"
        )
    dassault_keys = _enum_subkeys(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Dassault Systemes")

    return {
        "checked": True,
        "hkcr_clsid": hkcr_clsid,
        "hklm_clsid": hklm_clsid,
        "dassault_systemes_keys": dassault_keys,
        "local_server32": local_server32,
    }


def _has_module(name: str) -> bool:
    """Safely check if a dotted module exists without raising when parent is absent."""
    try:
        return importlib.util.find_spec(name) is not None
    except ModuleNotFoundError:
        return False


def _probe_active_com() -> dict[str, Any]:
    """Attempt strictly read-only attach to active CATIA.Application COM object."""
    pywin32_available = _has_module("win32com.client")
    if sys.platform != "win32":
        return {
            "pywin32_available": pywin32_available,
            "attempted": False,
            "connected": False,
            "hresult": None,
            "hresult_hex": None,
            "error": "Non-Windows platform",
            "version": None,
            "caption": None,
        }
    if not pywin32_available:
        return {
            "pywin32_available": False,
            "attempted": False,
            "connected": False,
            "hresult": None,
            "hresult_hex": None,
            "error": "pywin32 is not installed in the active Python environment",
            "version": None,
            "caption": None,
        }

    import pywintypes
    import win32com.client

    try:
        app = win32com.client.GetActiveObject("CATIA.Application")
        version: str | None = None
        caption: str | None = None
        try:
            sys_cfg = app.SystemConfiguration
            release = getattr(sys_cfg, "Release", None)
            sp = getattr(sys_cfg, "ServicePack", None)
            if release is not None:
                version = f"V5R{release}" + (f"SP{sp}" if sp is not None else "")
        except Exception:
            version = None
        try:
            caption = str(app.Caption)
        except Exception:
            caption = None
        return {
            "pywin32_available": True,
            "attempted": True,
            "connected": True,
            "hresult": 0,
            "hresult_hex": "0x00000000",
            "error": None,
            "version": version,
            "caption": caption,
        }
    except pywintypes.com_error as exc:
        hresult = int(exc.args[0]) if exc.args else -1
        message = str(exc.args[1]) if len(exc.args) > 1 else str(exc)
        return {
            "pywin32_available": True,
            "attempted": True,
            "connected": False,
            "hresult": hresult,
            "hresult_hex": format_hresult(hresult),
            "error": message,
            "version": None,
            "caption": None,
        }
    except Exception as exc:  # pragma: no cover - defensive fallback
        return {
            "pywin32_available": True,
            "attempted": True,
            "connected": False,
            "hresult": None,
            "hresult_hex": None,
            "error": str(exc),
            "version": None,
            "caption": None,
        }


def run_doctor(
    *,
    _registry_probe: dict[str, Any] | None = None,
    _com_probe: dict[str, Any] | None = None,
    _platform_name: str | None = None,
) -> DoctorReport:
    """Execute read-only host capability probe for CATIA V5 COM automation.

    Optional private keyword hooks allow deterministic unit testing across platforms.
    """
    os_name = _platform_name or platform.system()
    platform_info: dict[str, str] = {
        "os": os_name,
        "os_release": platform.release(),
        "architecture": platform.architecture()[0],
        "python": platform.python_version(),
    }

    if os_name != "Windows":
        return DoctorReport(
            software="catia",
            available=False,
            status="OFFLINE_ONLY",
            version=None,
            executable=None,
            capabilities=list(OFFLINE_CAPABILITIES),
            blocking_reason=(
                "CATIA V5 COM automation requires Windows with pywin32 and a licensed CATIA V5 installation. "
                "Offline validation, analytical geometry checking, VBScript generation, and mock-COM simulation remain available."
            ),
            platform_info=platform_info,
            diagnostics={
                "probed_at_utc": datetime.now(timezone.utc).isoformat(),
                "progid": "CATIA.Application",
                "registry": {"checked": False, "reason": f"Unsupported OS for COM: {os_name}"},
                "com": {"attempted": False, "connected": False},
            },
        )

    registry = _registry_probe if _registry_probe is not None else _probe_windows_registry()
    com = _com_probe if _com_probe is not None else _probe_active_com()

    progid_registered = bool(registry.get("hkcr_clsid") or registry.get("hklm_clsid"))
    executable: str | None = registry.get("local_server32")
    capabilities = list(OFFLINE_CAPABILITIES)

    status: DoctorStatus
    available = False
    version: str | None = com.get("version")
    blocking_reason: str | None = None

    if com.get("connected"):
        status = "AVAILABLE"
        available = True
        capabilities.append("live_com_execution")
    elif not com.get("pywin32_available"):
        status = "BLOCKED" if not progid_registered else "DEGRADED"
        blocking_reason = (
            "pywin32 is not installed; install optional dependency 'ai-catia-automation[win]' "
            "on a Windows host with CATIA V5."
        )
    elif com.get("hresult") == MK_E_UNAVAILABLE or progid_registered:
        status = "DEGRADED"
        blocking_reason = (
            f"CATIA V5 COM ProgID 'CATIA.Application' is registered, but no active CATIA V5 session is running "
            f"(HRESULT {com.get('hresult_hex')}: {com.get('error')}). Launch CATIA V5 manually before live execution."
        )
    else:
        status = "BLOCKED"
        hr_hex = com.get("hresult_hex") or "UNKNOWN"
        hr_msg = com.get("error") or "Invalid class string"
        blocking_reason = (
            f"CATIA V5 COM ProgID 'CATIA.Application' is not registered on this host "
            f"(HRESULT {hr_hex}: {hr_msg}). Live CATIA COM execution is blocked until run on a licensed CATIA V5 workstation."
        )

    return DoctorReport(
        software="catia",
        available=available,
        status=status,
        version=version,
        executable=executable,
        capabilities=capabilities,
        blocking_reason=blocking_reason,
        platform_info=platform_info,
        diagnostics={
            "probed_at_utc": datetime.now(timezone.utc).isoformat(),
            "progid": "CATIA.Application",
            "progid_registered": progid_registered,
            "registry": registry,
            "com": com,
        },
    )
