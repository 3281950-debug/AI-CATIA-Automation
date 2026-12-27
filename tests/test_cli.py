"""Tests for `catiaauto` CLI JSON contracts and exit codes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from catia_automation.cli import main

pytestmark = pytest.mark.offline


def test_cli_doctor_json(capsys: pytest.CaptureFixture[str]) -> None:
    rc = main(["doctor", "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["software"] == "catia"
    assert payload["status"] in ("AVAILABLE", "DEGRADED", "BLOCKED", "OFFLINE_ONLY")
    assert "capabilities" in payload
    assert "platform_info" in payload


def test_cli_validate_plan_and_run_mock(
    tmp_path: Path, examples_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    spec_path = str(examples_dir / "01_mounting_plate_4hole.yaml")

    rc_val = main(["validate", spec_path, "--json"])
    assert rc_val == 0
    val_out = json.loads(capsys.readouterr().out)
    assert val_out["valid"] is True
    assert val_out["spec_name"] == "mounting_plate_4hole"

    rc_plan = main(["plan", spec_path, "--output", str(tmp_path / "plan"), "--json"])
    assert rc_plan == 0
    plan_out = json.loads(capsys.readouterr().out)
    assert plan_out["status"] == "DRY_RUN"
    assert len(plan_out["artifacts"]) == 3

    rc_run = main(
        ["run", spec_path, "--output", str(tmp_path / "run_mock"), "--backend", "mock", "--json"]
    )
    assert rc_run == 0
    run_out = json.loads(capsys.readouterr().out)
    assert run_out["status"] == "SUCCESS"
    assert run_out["backend"] == "mock_com"
    assert run_out["verification"]["simulated"] is True


def test_cli_batch_export_mock_and_wrong_spec_type(
    tmp_path: Path, examples_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    batch_path = str(examples_dir / "05_batch_export_job.yaml")
    rc = main(
        [
            "batch-export",
            batch_path,
            "--output",
            str(tmp_path / "batch"),
            "--backend",
            "mock",
            "--json",
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "SUCCESS"
    assert out["metrics"]["exported_file_count"] == 12

    # Wrong spec type passed to batch-export returns clean exit code 1
    part_path = str(examples_dir / "01_mounting_plate_4hole.yaml")
    rc_bad = main(["batch-export", part_path, "--output", str(tmp_path / "bad"), "--json"])
    assert rc_bad == 1
    err_out = json.loads(capsys.readouterr().out)
    assert err_out["error_code"] == "WRONG_SPEC_TYPE"


def test_cli_validate_missing_file_returns_structured_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rc = main(["validate", str(tmp_path / "does_not_exist.yaml"), "--json"])
    assert rc == 1
    out = json.loads(capsys.readouterr().out)
    assert out["valid"] is False
    assert out["issues"][0]["code"] == "SPEC_PARSE_OR_SCHEMA_ERROR"


def test_cli_run_com_returns_honest_blocked_when_catia_absent(
    tmp_path: Path,
    examples_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from catia_automation.doctor import CO_E_CLASSSTRING, run_doctor

    def _blocked_doctor() -> object:
        return run_doctor(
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

    monkeypatch.setattr("catia_automation.modeling.run_doctor", _blocked_doctor)
    spec_path = str(examples_dir / "01_mounting_plate_4hole.yaml")
    rc = main(
        ["run", spec_path, "--output", str(tmp_path / "live_attempt"), "--backend", "com", "--json"]
    )
    assert rc == 2
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "BLOCKED"
    assert out["error_code"] == "CATIA_COM_UNAVAILABLE"
    assert out["verification"]["hresult_hex"] == "0x800401F3"
    assert out["verification"]["offline_plan_generated"] is True


def test_host_probe_evidence_artifact_is_valid_doctor_report(examples_dir: Path) -> None:
    from catia_automation.schemas import DoctorReport

    evidence_path = examples_dir.parent / "docs" / "evidence" / "host_probe_evidence.json"
    assert evidence_path.exists()
    raw = json.loads(evidence_path.read_text(encoding="utf-8"))
    report = DoctorReport.model_validate(raw)
    assert report.software == "catia"
    assert report.available is False
    assert report.status == "BLOCKED"
    assert report.diagnostics["com"]["hresult_hex"] == "0x800401F3"

