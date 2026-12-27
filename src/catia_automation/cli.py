"""Command-line interface (`catiaauto`) conforming to SYNAPSE Platform Contract v2.0."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from catia_automation import __version__
from catia_automation.doctor import run_doctor
from catia_automation.geometry_validator import validate_spec
from catia_automation.modeling import BackendMode, plan_workflow, run_workflow
from catia_automation.schemas import (
    BatchExportSpec,
    ExecutionResult,
    ValidationIssue,
    ValidationReport,
    load_spec,
)


def _emit(payload: dict[str, Any], *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=True))
        return
    for key, value in payload.items():
        if isinstance(value, (dict, list)):
            print(f"{key}: {json.dumps(value, ensure_ascii=True)}")
        else:
            print(f"{key}: {value}")


def _cmd_doctor(args: argparse.Namespace) -> int:
    report = run_doctor()
    _emit(report.model_dump(), as_json=bool(args.json))
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    spec_path = Path(args.spec)
    try:
        spec = load_spec(spec_path)
    except (FileNotFoundError, ValueError, ValidationError) as exc:
        err_report = ValidationReport(
            valid=False,
            spec_type="unknown",
            spec_name=spec_path.stem,
            issues=[
                ValidationIssue(
                    severity="error",
                    code="SPEC_PARSE_OR_SCHEMA_ERROR",
                    message=str(exc),
                    location=str(spec_path),
                )
            ],
            metrics={},
        )
        _emit(err_report.model_dump(), as_json=bool(args.json))
        return 1

    report = validate_spec(spec)
    _emit(report.model_dump(), as_json=bool(args.json))
    return 0 if report.valid else 1


def _cmd_plan(args: argparse.Namespace) -> int:
    spec_path = Path(args.spec)
    out_dir = Path(args.output)
    try:
        spec = load_spec(spec_path)
    except (FileNotFoundError, ValueError, ValidationError) as exc:
        err = ExecutionResult(
            status="FAILED",
            exit_code=1,
            backend="offline_planner",
            spec_type="unknown",
            spec_name=spec_path.stem,
            error_code="SPEC_LOAD_ERROR",
            error_message=str(exc),
        )
        _emit(err.model_dump(), as_json=bool(args.json))
        return 1

    result = plan_workflow(spec, out_dir, base_dir=spec_path.parent)
    _emit(result.model_dump(), as_json=bool(args.json))
    return result.exit_code


def _cmd_run(args: argparse.Namespace) -> int:
    spec_path = Path(args.spec)
    out_dir = Path(args.output)
    backend_mode: BackendMode = args.backend
    try:
        spec = load_spec(spec_path)
    except (FileNotFoundError, ValueError, ValidationError) as exc:
        err = ExecutionResult(
            status="FAILED",
            exit_code=1,
            backend=backend_mode,
            spec_type="unknown",
            spec_name=spec_path.stem,
            error_code="SPEC_LOAD_ERROR",
            error_message=str(exc),
        )
        _emit(err.model_dump(), as_json=bool(args.json))
        return 1

    result = run_workflow(
        spec,
        out_dir,
        backend_mode=backend_mode,
        dry_run=bool(args.dry_run),
        base_dir=spec_path.parent,
    )
    _emit(result.model_dump(), as_json=bool(args.json))
    return result.exit_code


def _cmd_batch_export(args: argparse.Namespace) -> int:
    spec_path = Path(args.batch_spec)
    out_dir = Path(args.output)
    backend_mode: BackendMode = args.backend
    try:
        spec = load_spec(spec_path)
    except (FileNotFoundError, ValueError, ValidationError) as exc:
        err = ExecutionResult(
            status="FAILED",
            exit_code=1,
            backend=backend_mode,
            spec_type="batch_export",
            spec_name=spec_path.stem,
            error_code="SPEC_LOAD_ERROR",
            error_message=str(exc),
        )
        _emit(err.model_dump(), as_json=bool(args.json))
        return 1

    if not isinstance(spec, BatchExportSpec):
        err = ExecutionResult(
            status="FAILED",
            exit_code=1,
            backend=backend_mode,
            spec_type=spec.spec_type,
            spec_name=spec.name,
            error_code="WRONG_SPEC_TYPE",
            error_message=f"batch-export requires spec_type='batch_export', got '{spec.spec_type}'.",
        )
        _emit(err.model_dump(), as_json=bool(args.json))
        return 1

    result = run_workflow(
        spec,
        out_dir,
        backend_mode=backend_mode,
        dry_run=bool(args.dry_run),
        base_dir=spec_path.parent,
    )
    _emit(result.model_dump(), as_json=bool(args.json))
    return result.exit_code


def _cmd_mcp_serve(args: argparse.Namespace) -> int:
    from catia_automation.mcp_server import serve_stdio

    serve_stdio(Path(args.workdir))
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level `catiaauto` CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="catiaauto",
        description="Declarative CATIA V5 automation, offline geometry validation, VBScript R20 codegen, and MCP server.",
    )
    parser.add_argument("--version", action="version", version=f"catiaauto {__version__}")

    subparsers = parser.add_subparsers(dest="command", required=True)

    p_doctor = subparsers.add_parser("doctor", help="Probe host CATIA V5 COM & registry status (read-only).")
    p_doctor.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    p_doctor.set_defaults(func=_cmd_doctor)

    p_validate = subparsers.add_parser("validate", help="Validate a spec YAML/JSON offline.")
    p_validate.add_argument("spec", help="Path to PartSpec, AssemblySpec, or BatchExportSpec file.")
    p_validate.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    p_validate.set_defaults(func=_cmd_validate)

    p_plan = subparsers.add_parser("plan", help="Generate R20 VBScript macro, geometry report, and plan offline.")
    p_plan.add_argument("spec", help="Path to declarative spec YAML/JSON file.")
    p_plan.add_argument("--output", "-o", required=True, help="Output directory for generated plan artifacts.")
    p_plan.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    p_plan.set_defaults(func=_cmd_plan)

    p_run = subparsers.add_parser("run", help="Run a CATIA workflow (live COM, mock COM, or dry-run).")
    p_run.add_argument("spec", help="Path to declarative spec YAML/JSON file.")
    p_run.add_argument("--output", "-o", required=True, help="Output directory for artifacts.")
    p_run.add_argument(
        "--backend",
        choices=("auto", "com", "mock"),
        default="auto",
        help="Execution backend: 'auto' (live COM if available else BLOCKED), 'com', or 'mock'.",
    )
    p_run.add_argument("--dry-run", action="store_true", help="Plan offline without touching COM.")
    p_run.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    p_run.set_defaults(func=_cmd_run)

    p_batch = subparsers.add_parser("batch-export", help="Batch export CATIA documents to STEP/IGES/STL/PDF/PNG.")
    p_batch.add_argument("batch_spec", help="Path to BatchExportSpec YAML/JSON file.")
    p_batch.add_argument("--output", "-o", required=True, help="Output directory for exports and manifest.")
    p_batch.add_argument(
        "--backend",
        choices=("auto", "com", "mock"),
        default="auto",
        help="Execution backend: 'auto', 'com', or 'mock'.",
    )
    p_batch.add_argument("--dry-run", action="store_true", help="Plan batch export offline without touching COM.")
    p_batch.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    p_batch.set_defaults(func=_cmd_batch_export)

    p_mcp = subparsers.add_parser("mcp", help="MCP server subcommands.")
    mcp_sub = p_mcp.add_subparsers(dest="mcp_command", required=True)
    p_mcp_serve = mcp_sub.add_parser("serve", help="Run local stdio MCP server.")
    p_mcp_serve.add_argument("--workdir", default=".", help="Workspace directory exposed to MCP tools.")
    p_mcp_serve.set_defaults(func=_cmd_mcp_serve)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point returning process exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    handler = args.func
    return int(handler(args))


if __name__ == "__main__":
    sys.exit(main())
