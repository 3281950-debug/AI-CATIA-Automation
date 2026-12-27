"""High-level PartBuilder, AssemblyBuilder, BatchProcessor, and workflow orchestrators."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Literal

from catia_automation.com_backend import (
    CatiaBackend,
    CatiaBackendError,
    CatiaComUnavailableError,
    MockCatiaBackend,
    Win32CatiaBackend,
)
from catia_automation.doctor import run_doctor
from catia_automation.geometry_validator import (
    validate_assembly,
    validate_batch_export,
    validate_part,
    validate_spec,
)
from catia_automation.schemas import (
    AssemblySpec,
    BatchExportSpec,
    ExecutionResult,
    PartSpec,
    ValidationReport,
)
from catia_automation.vbs_codegen import (
    generate_assembly_macro,
    generate_batch_export_macro,
    generate_part_macro,
)

BackendMode = Literal["auto", "com", "mock"]


def resolve_batch_sources(spec: BatchExportSpec, base_dir: Path | None = None) -> list[str]:
    """Resolve explicit source_files plus glob matches from source_dir."""
    resolved: list[str] = list(spec.source_files)
    if spec.source_dir:
        src_root = Path(spec.source_dir)
        if not src_root.is_absolute() and base_dir is not None:
            src_root = base_dir / src_root
        if src_root.exists() and src_root.is_dir():
            for pattern in spec.file_patterns:
                for match in sorted(src_root.glob(pattern)):
                    if match.is_file():
                        s = str(match)
                        if s not in resolved:
                            resolved.append(s)
    return resolved


class PartBuilder:
    """Orchestrates parametric CATPart validation, VBScript generation, build, and perturbation checks."""

    def __init__(self, backend: CatiaBackend) -> None:
        self.backend = backend

    def build(
        self,
        spec: PartSpec,
        output_dir: Path,
        *,
        run_perturbation: bool = True,
    ) -> ExecutionResult:
        output_dir.mkdir(parents=True, exist_ok=True)
        validation = validate_part(spec)
        geo_report_path = output_dir / f"{spec.name}_geometry_report.json"
        geo_report_path.write_text(validation.model_dump_json(indent=2), encoding="utf-8")

        if not validation.valid:
            first_err = next((i for i in validation.issues if i.severity == "error"), None)
            return ExecutionResult(
                status="FAILED",
                exit_code=1,
                backend=self.backend.backend_name,
                spec_type=spec.spec_type,
                spec_name=spec.name,
                artifacts=[str(geo_report_path)],
                metrics=validation.metrics,
                verification={"validation_passed": False},
                error_code=first_err.code if first_err else "VALIDATION_FAILED",
                error_message=first_err.message if first_err else "PartSpec validation failed.",
            )

        catpart_target = output_dir / f"{spec.name}.CATPart"
        macro_source = generate_part_macro(spec, catpart_target, run_perturbation=run_perturbation)
        macro_path = output_dir / f"{spec.name}.vbs"
        macro_path.write_text(macro_source, encoding="utf-8")

        artifacts = [str(geo_report_path), str(macro_path)]
        closed_docs: list[str] = []
        before_snap = None
        after_snap = None
        try:
            before_snap = self.backend.connect()
            com_out = self.backend.build_part(
                spec, catpart_target, macro_source, run_perturbation=run_perturbation
            )
            if "artifact_path" in com_out:
                artifacts.append(str(com_out["artifact_path"]))
            elif catpart_target.exists():
                artifacts.append(str(catpart_target))
        except CatiaComUnavailableError as exc:
            return ExecutionResult(
                status="BLOCKED",
                exit_code=2,
                backend=self.backend.backend_name,
                spec_type=spec.spec_type,
                spec_name=spec.name,
                artifacts=artifacts,
                metrics=validation.metrics,
                verification={"live_com_connected": False, "hresult": exc.hresult_hex},
                error_code="CATIA_COM_UNAVAILABLE",
                error_message=str(exc),
            )
        except CatiaBackendError as exc:
            return ExecutionResult(
                status="FAILED",
                exit_code=1,
                backend=self.backend.backend_name,
                spec_type=spec.spec_type,
                spec_name=spec.name,
                artifacts=artifacts,
                metrics=validation.metrics,
                verification={"backend_error": True},
                error_code="CATIA_EXECUTION_ERROR",
                error_message=str(exc),
            )
        finally:
            if before_snap is not None:
                closed_docs = self.backend.close_owned_documents()
                after_snap = self.backend.snapshot()
                self.backend.disconnect()

        analytical_vol = float(validation.metrics["estimated_volume_mm3"])
        measured_vol = float(com_out.get("volume_mm3", analytical_vol))
        vol_rel_err_pct = (
            abs(measured_vol - analytical_vol) / analytical_vol * 100.0
            if analytical_vol > 0
            else 0.0
        )

        result = ExecutionResult(
            status="SUCCESS",
            exit_code=0,
            backend=self.backend.backend_name,
            spec_type=spec.spec_type,
            spec_name=spec.name,
            artifacts=artifacts,
            metrics={
                **validation.metrics,
                "measured_volume_mm3": round(measured_vol, 4),
                "volume_agreement_error_pct": round(vol_rel_err_pct, 4),
                "backend_perturbations": com_out.get("perturbations", []),
            },
            verification={
                "validation_passed": True,
                "simulated": not self.backend.is_live,
                "volume_within_tolerance": vol_rel_err_pct <= spec.volume_tolerance_pct,
                "owned_documents_closed": closed_docs,
                "session_documents_before": len(before_snap.documents) if before_snap else 0,
                "session_documents_after": len(after_snap.documents) if after_snap else 0,
                "parameters_restored": com_out.get("parameters_restored", {}),
            },
        )
        result_path = output_dir / f"{spec.name}_execution_result.json"
        result_path.write_text(result.model_dump_json(indent=2), encoding="utf-8")
        result.artifacts.append(str(result_path))
        return result


class AssemblyBuilder:
    """Orchestrates CATProduct validation, VBScript generation, constraint solve, and clash checks."""

    def __init__(self, backend: CatiaBackend) -> None:
        self.backend = backend

    def build(self, spec: AssemblySpec, output_dir: Path) -> ExecutionResult:
        output_dir.mkdir(parents=True, exist_ok=True)
        validation = validate_assembly(spec)
        geo_report_path = output_dir / f"{spec.name}_assembly_report.json"
        geo_report_path.write_text(validation.model_dump_json(indent=2), encoding="utf-8")

        if not validation.valid:
            first_err = next((i for i in validation.issues if i.severity == "error"), None)
            return ExecutionResult(
                status="FAILED",
                exit_code=1,
                backend=self.backend.backend_name,
                spec_type=spec.spec_type,
                spec_name=spec.name,
                artifacts=[str(geo_report_path)],
                metrics=validation.metrics,
                verification={"validation_passed": False},
                error_code=first_err.code if first_err else "ASSEMBLY_VALIDATION_FAILED",
                error_message=first_err.message if first_err else "AssemblySpec validation failed.",
            )

        catproduct_target = output_dir / f"{spec.name}.CATProduct"
        macro_source = generate_assembly_macro(spec, catproduct_target)
        macro_path = output_dir / f"{spec.name}.vbs"
        macro_path.write_text(macro_source, encoding="utf-8")

        artifacts = [str(geo_report_path), str(macro_path)]
        closed_docs: list[str] = []
        before_snap = None
        after_snap = None
        try:
            before_snap = self.backend.connect()
            com_out = self.backend.build_assembly(spec, catproduct_target, macro_source)
            if "artifact_path" in com_out:
                artifacts.append(str(com_out["artifact_path"]))
            elif catproduct_target.exists():
                artifacts.append(str(catproduct_target))
        except CatiaComUnavailableError as exc:
            return ExecutionResult(
                status="BLOCKED",
                exit_code=2,
                backend=self.backend.backend_name,
                spec_type=spec.spec_type,
                spec_name=spec.name,
                artifacts=artifacts,
                metrics=validation.metrics,
                verification={"live_com_connected": False, "hresult": exc.hresult_hex},
                error_code="CATIA_COM_UNAVAILABLE",
                error_message=str(exc),
            )
        except CatiaBackendError as exc:
            return ExecutionResult(
                status="FAILED",
                exit_code=1,
                backend=self.backend.backend_name,
                spec_type=spec.spec_type,
                spec_name=spec.name,
                artifacts=artifacts,
                metrics=validation.metrics,
                verification={"backend_error": True},
                error_code="CATIA_EXECUTION_ERROR",
                error_message=str(exc),
            )
        finally:
            if before_snap is not None:
                closed_docs = self.backend.close_owned_documents()
                after_snap = self.backend.snapshot()
                self.backend.disconnect()

        constraints_solved = all(
            c.get("status", 1) == 0 for c in com_out.get("constraints", [])
        )
        penetrations = [c for c in com_out.get("clashes", []) if c.get("type") == 0]

        result = ExecutionResult(
            status="SUCCESS",
            exit_code=0,
            backend=self.backend.backend_name,
            spec_type=spec.spec_type,
            spec_name=spec.name,
            artifacts=artifacts,
            metrics={
                **validation.metrics,
                "constraints": com_out.get("constraints", []),
                "clashes": com_out.get("clashes", []),
            },
            verification={
                "validation_passed": True,
                "simulated": not self.backend.is_live,
                "all_constraints_solved": constraints_solved,
                "zero_penetrations": len(penetrations) == 0,
                "temporary_clash_removed": bool(com_out.get("temporary_clash_removed", True)),
                "owned_documents_closed": closed_docs,
                "session_documents_before": len(before_snap.documents) if before_snap else 0,
                "session_documents_after": len(after_snap.documents) if after_snap else 0,
            },
        )
        result_path = output_dir / f"{spec.name}_execution_result.json"
        result_path.write_text(result.model_dump_json(indent=2), encoding="utf-8")
        result.artifacts.append(str(result_path))
        return result


class BatchProcessor:
    """Orchestrates batch export planning, VBScript generation, execution, and SHA-256 manifest."""

    def __init__(self, backend: CatiaBackend) -> None:
        self.backend = backend

    def execute(
        self,
        spec: BatchExportSpec,
        output_dir: Path,
        *,
        base_dir: Path | None = None,
    ) -> ExecutionResult:
        output_dir.mkdir(parents=True, exist_ok=True)
        validation = validate_batch_export(spec)
        report_path = output_dir / f"{spec.name}_batch_validation.json"
        report_path.write_text(validation.model_dump_json(indent=2), encoding="utf-8")

        if not validation.valid:
            first_err = next((i for i in validation.issues if i.severity == "error"), None)
            return ExecutionResult(
                status="FAILED",
                exit_code=1,
                backend=self.backend.backend_name,
                spec_type=spec.spec_type,
                spec_name=spec.name,
                artifacts=[str(report_path)],
                metrics=validation.metrics,
                verification={"validation_passed": False},
                error_code=first_err.code if first_err else "BATCH_VALIDATION_FAILED",
                error_message=first_err.message if first_err else "BatchExportSpec validation failed.",
            )

        sources = resolve_batch_sources(spec, base_dir=base_dir)
        macro_source = generate_batch_export_macro(spec, sources, output_dir)
        macro_path = output_dir / f"{spec.name}_batch_export.vbs"
        macro_path.write_text(macro_source, encoding="utf-8")
        artifacts = [str(report_path), str(macro_path)]

        closed_docs: list[str] = []
        before_snap = None
        after_snap = None
        try:
            before_snap = self.backend.connect()
            com_out = self.backend.export_batch(spec, sources, output_dir, macro_source)
        except CatiaComUnavailableError as exc:
            return ExecutionResult(
                status="BLOCKED",
                exit_code=2,
                backend=self.backend.backend_name,
                spec_type=spec.spec_type,
                spec_name=spec.name,
                artifacts=artifacts,
                metrics={**validation.metrics, "resolved_source_count": len(sources)},
                verification={"live_com_connected": False, "hresult": exc.hresult_hex},
                error_code="CATIA_COM_UNAVAILABLE",
                error_message=str(exc),
            )
        except CatiaBackendError as exc:
            return ExecutionResult(
                status="FAILED",
                exit_code=1,
                backend=self.backend.backend_name,
                spec_type=spec.spec_type,
                spec_name=spec.name,
                artifacts=artifacts,
                metrics={**validation.metrics, "resolved_source_count": len(sources)},
                verification={"backend_error": True},
                error_code="CATIA_EXPORT_ERROR",
                error_message=str(exc),
            )
        finally:
            if before_snap is not None:
                closed_docs = self.backend.close_owned_documents()
                after_snap = self.backend.snapshot()
                self.backend.disconnect()

        export_entries: list[dict[str, Any]] = list(com_out.get("exports", []))
        for entry in export_entries:
            out_file = Path(str(entry["output"]))
            if out_file.exists():
                artifacts.append(str(out_file))
                if "sha256" not in entry:
                    entry["sha256"] = hashlib.sha256(out_file.read_bytes()).hexdigest()

        manifest_path: Path | None = None
        if spec.generate_sha256_manifest:
            manifest_path = output_dir / f"{spec.name}_sha256_manifest.json"
            manifest_payload = {
                "job_name": spec.name,
                "backend": self.backend.backend_name,
                "simulated": not self.backend.is_live,
                "source_count": len(sources),
                "export_count": len(export_entries),
                "exports": export_entries,
            }
            manifest_path.write_text(json.dumps(manifest_payload, indent=2), encoding="utf-8")
            artifacts.append(str(manifest_path))

        result = ExecutionResult(
            status="SUCCESS",
            exit_code=0,
            backend=self.backend.backend_name,
            spec_type=spec.spec_type,
            spec_name=spec.name,
            artifacts=artifacts,
            metrics={
                **validation.metrics,
                "resolved_source_count": len(sources),
                "exported_file_count": len(export_entries),
            },
            verification={
                "validation_passed": True,
                "simulated": not self.backend.is_live,
                "sha256_manifest_generated": manifest_path is not None,
                "owned_documents_closed": closed_docs,
                "session_documents_before": len(before_snap.documents) if before_snap else 0,
                "session_documents_after": len(after_snap.documents) if after_snap else 0,
            },
        )
        result_path = output_dir / f"{spec.name}_execution_result.json"
        result_path.write_text(result.model_dump_json(indent=2), encoding="utf-8")
        result.artifacts.append(str(result_path))
        return result


def plan_workflow(
    spec: PartSpec | AssemblySpec | BatchExportSpec,
    output_dir: Path,
    *,
    base_dir: Path | None = None,
) -> ExecutionResult:
    """Strictly offline planning: validate spec, compute geometry report, and emit R20 VBScript."""
    output_dir.mkdir(parents=True, exist_ok=True)
    validation: ValidationReport = validate_spec(spec)
    geo_path = output_dir / f"{spec.name}_validation_report.json"
    geo_path.write_text(validation.model_dump_json(indent=2), encoding="utf-8")

    if not validation.valid:
        first_err = next((i for i in validation.issues if i.severity == "error"), None)
        return ExecutionResult(
            status="FAILED",
            exit_code=1,
            backend="offline_planner",
            spec_type=spec.spec_type,
            spec_name=spec.name,
            artifacts=[str(geo_path)],
            metrics=validation.metrics,
            verification={"validation_passed": False},
            error_code=first_err.code if first_err else "VALIDATION_FAILED",
            error_message=first_err.message if first_err else "Spec validation failed.",
        )

    if isinstance(spec, PartSpec):
        macro = generate_part_macro(spec, output_dir / f"{spec.name}.CATPart")
    elif isinstance(spec, AssemblySpec):
        macro = generate_assembly_macro(spec, output_dir / f"{spec.name}.CATProduct")
    else:
        sources = resolve_batch_sources(spec, base_dir=base_dir)
        macro = generate_batch_export_macro(spec, sources, output_dir)

    macro_path = output_dir / f"{spec.name}.vbs"
    macro_path.write_text(macro, encoding="utf-8")

    plan_summary = {
        "spec_type": spec.spec_type,
        "spec_name": spec.name,
        "validation_passed": True,
        "macro_file": str(macro_path),
        "macro_sha256": hashlib.sha256(macro.encode("utf-8")).hexdigest(),
        "macro_line_count": len(macro.splitlines()),
        "metrics": validation.metrics,
    }
    plan_path = output_dir / f"{spec.name}_plan.json"
    plan_path.write_text(json.dumps(plan_summary, indent=2), encoding="utf-8")

    return ExecutionResult(
        status="DRY_RUN",
        exit_code=0,
        backend="offline_planner",
        spec_type=spec.spec_type,
        spec_name=spec.name,
        artifacts=[str(geo_path), str(macro_path), str(plan_path)],
        metrics={
            **validation.metrics,
            "macro_sha256": plan_summary["macro_sha256"],
            "macro_line_count": plan_summary["macro_line_count"],
        },
        verification={"validation_passed": True, "dry_run": True},
    )


def run_workflow(
    spec: PartSpec | AssemblySpec | BatchExportSpec,
    output_dir: Path,
    *,
    backend_mode: BackendMode = "auto",
    dry_run: bool = False,
    base_dir: Path | None = None,
) -> ExecutionResult:
    """Execute a PartSpec, AssemblySpec, or BatchExportSpec on offline planner, mock, or live COM."""
    if dry_run:
        return plan_workflow(spec, output_dir, base_dir=base_dir)

    backend: CatiaBackend
    if backend_mode == "mock":
        backend = MockCatiaBackend()
    elif backend_mode in ("com", "auto"):
        probe = run_doctor()
        if not probe.available:
            # Generate offline plan artifacts for inspection while honestly reporting BLOCKED
            plan_res = plan_workflow(spec, output_dir, base_dir=base_dir)
            return ExecutionResult(
                status="BLOCKED",
                exit_code=2,
                backend="win32_com",
                spec_type=spec.spec_type,
                spec_name=spec.name,
                artifacts=plan_res.artifacts,
                metrics=plan_res.metrics,
                verification={
                    "live_com_available": False,
                    "doctor_status": probe.status,
                    "hresult_hex": probe.diagnostics.get("com", {}).get("hresult_hex"),
                    "offline_plan_generated": plan_res.exit_code == 0,
                },
                error_code="CATIA_COM_UNAVAILABLE",
                error_message=probe.blocking_reason
                or "CATIA V5 live COM session is unavailable on this host.",
            )
        backend = Win32CatiaBackend()
    else:  # pragma: no cover - guarded by Literal typing
        raise ValueError(f"Unsupported backend_mode: {backend_mode}")

    if isinstance(spec, PartSpec):
        return PartBuilder(backend).build(spec, output_dir)
    if isinstance(spec, AssemblySpec):
        return AssemblyBuilder(backend).build(spec, output_dir)
    return BatchProcessor(backend).execute(spec, output_dir, base_dir=base_dir)
