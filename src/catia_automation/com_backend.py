"""CATIA V5 COM backend protocol, live Win32 COM adapter, and deterministic stateful mock backend."""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel, Field

from catia_automation.doctor import format_hresult
from catia_automation.geometry_validator import (
    _apply_parameter_value,
    compute_export_filename,
    validate_assembly,
    validate_part,
)
from catia_automation.schemas import AssemblySpec, BatchExportSpec, PartSpec


class CatiaBackendError(RuntimeError):
    """Base error raised by CATIA backends."""


class CatiaComUnavailableError(CatiaBackendError):
    """Raised when live CATIA V5 COM attach fails."""

    def __init__(self, message: str, *, hresult: int | None = None) -> None:
        super().__init__(message)
        self.hresult = hresult
        self.hresult_hex = format_hresult(hresult) if hresult is not None else None


class OpenDocumentInfo(BaseModel):
    """Metadata for a single open document in a CATIA session snapshot."""

    path: str
    saved: bool = True
    owned_by_run: bool = False


class SessionSnapshot(BaseModel):
    """Before/after session snapshot ensuring document ownership safety."""

    backend: str
    window_count: int
    documents: list[OpenDocumentInfo] = Field(default_factory=list)
    timestamp_utc: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


class CatiaBackend(Protocol):
    """Unified backend protocol implemented by live Win32 COM and offline Mock backends."""

    backend_name: str
    is_live: bool

    def connect(self) -> SessionSnapshot: ...

    def snapshot(self) -> SessionSnapshot: ...

    def evaluate_vbs(self, source: str, entry_point: str = "Run") -> dict[str, Any]: ...

    def build_part(
        self,
        spec: PartSpec,
        output_path: Path,
        macro_source: str,
        *,
        run_perturbation: bool = True,
    ) -> dict[str, Any]: ...

    def build_assembly(
        self,
        spec: AssemblySpec,
        output_path: Path,
        macro_source: str,
    ) -> dict[str, Any]: ...

    def export_batch(
        self,
        spec: BatchExportSpec,
        source_files: list[str],
        output_dir: Path,
        macro_source: str,
    ) -> dict[str, Any]: ...

    def close_owned_documents(self) -> list[str]: ...

    def disconnect(self) -> None: ...


class Win32CatiaBackend:
    """Live Windows COM backend attaching strictly to an existing CATIA.Application session.

    Safety guarantees:
    - Never launches or terminates CATIA V5 processes.
    - Never alters Windows Registry or CATIA installation settings.
    - Tracks pre-existing documents in ``connect()`` and closes ONLY documents
      created or opened by this run.
    """

    backend_name: str = "win32_com"
    is_live: bool = True

    def __init__(self) -> None:
        self._app: Any = None
        self._preexisting_paths: set[str] = set()
        self._owned_paths: set[str] = set()

    @staticmethod
    def _iter_com_collection(coll: Any) -> list[Any]:
        return [coll.Item(i) for i in range(1, coll.Count + 1)]

    def connect(self) -> SessionSnapshot:
        if sys.platform != "win32":
            raise CatiaComUnavailableError(
                "Win32CatiaBackend requires Windows with pywin32 and a running CATIA V5 session."
            )
        try:
            import pywintypes
            import win32com.client
        except ImportError as exc:
            raise CatiaComUnavailableError(
                "pywin32 is not installed; install 'ai-catia-automation[win]' on Windows."
            ) from exc

        try:
            self._app = win32com.client.GetActiveObject("CATIA.Application")
        except pywintypes.com_error as exc:
            hresult = int(exc.args[0]) if exc.args else -1
            msg = str(exc.args[1]) if len(exc.args) > 1 else str(exc)
            raise CatiaComUnavailableError(
                f"Failed to attach to CATIA.Application (HRESULT {format_hresult(hresult)}: {msg}).",
                hresult=hresult,
            ) from exc

        snap = self.snapshot()
        self._preexisting_paths = {d.path.lower() for d in snap.documents}
        self._owned_paths.clear()
        return snap

    def _require_app(self) -> Any:
        if self._app is None:
            raise CatiaBackendError("Win32CatiaBackend is not connected. Call connect() first.")
        return self._app

    def snapshot(self) -> SessionSnapshot:
        app = self._require_app()
        docs: list[OpenDocumentInfo] = []
        for doc in self._iter_com_collection(app.Documents):
            full_name = str(doc.FullName)
            docs.append(
                OpenDocumentInfo(
                    path=full_name,
                    saved=bool(doc.Saved),
                    owned_by_run=full_name.lower() in self._owned_paths,
                )
            )
        return SessionSnapshot(
            backend=self.backend_name,
            window_count=int(app.Windows.Count),
            documents=docs,
        )

    def evaluate_vbs(self, source: str, entry_point: str = "Run") -> dict[str, Any]:
        app = self._require_app()
        before_paths = {d.path.lower() for d in self.snapshot().documents}
        raw_result = app.SystemService.Evaluate(source, 0, entry_point, (app,))
        after_snap = self.snapshot()
        for doc in after_snap.documents:
            lower = doc.path.lower()
            if lower not in before_paths and lower not in self._preexisting_paths:
                self._owned_paths.add(lower)
        if isinstance(raw_result, str):
            try:
                parsed = json.loads(raw_result)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                return {"raw_result": raw_result}
        return {"raw_result": raw_result}

    def build_part(
        self,
        spec: PartSpec,
        output_path: Path,
        macro_source: str,
        *,
        run_perturbation: bool = True,
    ) -> dict[str, Any]:
        _ = (spec, output_path, run_perturbation)
        return self.evaluate_vbs(macro_source, entry_point="Run")

    def build_assembly(
        self,
        spec: AssemblySpec,
        output_path: Path,
        macro_source: str,
    ) -> dict[str, Any]:
        _ = (spec, output_path)
        return self.evaluate_vbs(macro_source, entry_point="Run")

    def export_batch(
        self,
        spec: BatchExportSpec,
        source_files: list[str],
        output_dir: Path,
        macro_source: str,
    ) -> dict[str, Any]:
        _ = (spec, source_files, output_dir)
        return self.evaluate_vbs(macro_source, entry_point="Run")

    def close_owned_documents(self) -> list[str]:
        if self._app is None:
            return []
        closed: list[str] = []
        for doc in list(self._iter_com_collection(self._app.Documents)):
            full_name = str(doc.FullName)
            lower = full_name.lower()
            if lower in self._owned_paths and lower not in self._preexisting_paths:
                doc.Close()
                closed.append(full_name)
                self._owned_paths.discard(lower)
        return closed

    def disconnect(self) -> None:
        self._app = None


class MockCatiaBackend:
    """Deterministic stateful in-memory CATIA V5 session simulator for offline verification & CI."""

    backend_name: str = "mock_com"
    is_live: bool = False

    def __init__(self, *, preexisting_documents: list[str] | None = None) -> None:
        self._connected: bool = False
        self._preexisting_paths: set[str] = {
            p.lower() for p in (preexisting_documents or [])
        }
        self._documents: dict[str, OpenDocumentInfo] = {
            p.lower(): OpenDocumentInfo(path=p, saved=True, owned_by_run=False)
            for p in (preexisting_documents or [])
        }
        self._owned_paths: set[str] = set()
        self._parameter_store: dict[str, dict[str, float]] = {}
        self.evaluated_macros: list[str] = []

    def connect(self) -> SessionSnapshot:
        self._connected = True
        return self.snapshot()

    def _require_connected(self) -> None:
        if not self._connected:
            raise CatiaBackendError("MockCatiaBackend is not connected. Call connect() first.")

    def snapshot(self) -> SessionSnapshot:
        self._require_connected()
        docs = [
            OpenDocumentInfo(
                path=info.path,
                saved=info.saved,
                owned_by_run=key in self._owned_paths,
            )
            for key, info in self._documents.items()
        ]
        return SessionSnapshot(
            backend=self.backend_name,
            window_count=max(1, len(docs)),
            documents=docs,
        )

    def evaluate_vbs(self, source: str, entry_point: str = "Run") -> dict[str, Any]:
        self._require_connected()
        if f"Function {entry_point}(" not in source or "End Function" not in source:
            raise CatiaBackendError(
                f"VBScript macro is missing required 'Function {entry_point}(...)' / 'End Function' envelope."
            )
        self.evaluated_macros.append(source)
        return {
            "status": "OK",
            "simulated": True,
            "entry_point": entry_point,
            "macro_sha256": hashlib.sha256(source.encode("utf-8")).hexdigest(),
        }

    def build_part(
        self,
        spec: PartSpec,
        output_path: Path,
        macro_source: str,
        *,
        run_perturbation: bool = True,
    ) -> dict[str, Any]:
        self._require_connected()
        self.evaluate_vbs(macro_source, entry_point="Run")

        report = validate_part(spec)
        if not report.valid:
            errors = [f"{i.code}: {i.message}" for i in report.issues if i.severity == "error"]
            raise CatiaBackendError(
                f"Mock CATIA Update failed for part '{spec.name}': " + "; ".join(errors)
            )

        base_vol_mm3 = float(report.metrics["estimated_volume_mm3"])
        params_state: dict[str, float] = {p.name: p.value for p in spec.parameters}
        self._parameter_store[spec.name] = dict(params_state)

        perturbations: list[dict[str, Any]] = []
        if run_perturbation:
            bound_params: set[str] = set()
            for sk in spec.sketches:
                bound_params.update(sk.param_refs.values())
            for ft in spec.features:
                bound_params.update(ft.param_refs.values())

            for param in spec.parameters:
                if param.perturbation_delta is None or param.name not in bound_params:
                    continue
                original_value = params_state[param.name]
                try:
                    perturbed_value = original_value + param.perturbation_delta
                    params_state[param.name] = perturbed_value
                    perturbed_spec = _apply_parameter_value(spec, param.name, perturbed_value)
                    perturbed_report = validate_part(perturbed_spec)
                    perturbed_vol = float(perturbed_report.metrics["estimated_volume_mm3"])
                    perturbations.append(
                        {
                            "parameter": param.name,
                            "baseline_value": original_value,
                            "perturbed_value": perturbed_value,
                            "baseline_volume_mm3": round(base_vol_mm3, 4),
                            "perturbed_volume_mm3": round(perturbed_vol, 4),
                            "delta_volume_mm3": round(perturbed_vol - base_vol_mm3, 4),
                            "restored_value": original_value,
                        }
                    )
                finally:
                    # Guarantee parameter restoration even if an exception occurs
                    params_state[param.name] = original_value

        self._parameter_store[spec.name] = dict(params_state)

        # Save clearly labeled mock CATPart JSON artifact (never faking a binary CATIA V5 file)
        mock_artifact = output_path.with_name(output_path.name + ".mock.json")
        mock_artifact.parent.mkdir(parents=True, exist_ok=True)
        doc_payload = {
            "simulated_catia_document": True,
            "document_type": "CATPart",
            "intended_native_path": str(output_path),
            "part_name": spec.name,
            "units": spec.units,
            "parameters": params_state,
            "spa_volume_mm3": round(base_vol_mm3, 4),
            "estimated_mass_kg": report.metrics["estimated_mass_kg"],
            "bounding_box_mm": report.metrics["bounding_box_mm"],
            "feature_tree": [
                {"name": f.name, "kind": f.kind, "updated": True} for f in spec.features
            ],
            "perturbations": perturbations,
        }
        mock_artifact.write_text(json.dumps(doc_payload, indent=2), encoding="utf-8")

        doc_key = str(mock_artifact).lower()
        self._documents[doc_key] = OpenDocumentInfo(
            path=str(mock_artifact), saved=True, owned_by_run=True
        )
        self._owned_paths.add(doc_key)

        return {
            "status": "OK",
            "simulated": True,
            "part": spec.name,
            "artifact_path": str(mock_artifact),
            "volume_mm3": round(base_vol_mm3, 4),
            "mass_kg": report.metrics["estimated_mass_kg"],
            "parameters_restored": params_state,
            "perturbations": perturbations,
        }

    def build_assembly(
        self,
        spec: AssemblySpec,
        output_path: Path,
        macro_source: str,
    ) -> dict[str, Any]:
        self._require_connected()
        self.evaluate_vbs(macro_source, entry_point="Run")

        report = validate_assembly(spec)
        if not report.valid:
            errors = [f"{i.code}: {i.message}" for i in report.issues if i.severity == "error"]
            raise CatiaBackendError(
                f"Mock CATIA Assembly verification failed for '{spec.name}': " + "; ".join(errors)
            )

        constraints_out = [
            {"name": c.name, "type": c.constraint_type, "status": 0}
            for c in spec.constraints
        ]
        clashes_out = [
            {
                "first": check["component_a"],
                "second": check["component_b"],
                "type": check["conflict_type"],
                "status": check["status"],
                "value": check["penetration_mm"] if check["status"] == "penetration" else check["clearance_mm"],
            }
            for check in report.metrics.get("pairwise_checks", [])
            if check["conflict_type"] is not None
        ]

        mock_artifact = output_path.with_name(output_path.name + ".mock.json")
        mock_artifact.parent.mkdir(parents=True, exist_ok=True)
        doc_payload = {
            "simulated_catia_document": True,
            "document_type": "CATProduct",
            "intended_native_path": str(output_path),
            "assembly_name": spec.name,
            "components": [c.model_dump() for c in spec.components],
            "constraints": constraints_out,
            "clashes": clashes_out,
            "temporary_clash_removed": True,
        }
        mock_artifact.write_text(json.dumps(doc_payload, indent=2), encoding="utf-8")

        doc_key = str(mock_artifact).lower()
        self._documents[doc_key] = OpenDocumentInfo(
            path=str(mock_artifact), saved=True, owned_by_run=True
        )
        self._owned_paths.add(doc_key)

        return {
            "status": "OK",
            "simulated": True,
            "assembly": spec.name,
            "artifact_path": str(mock_artifact),
            "constraints": constraints_out,
            "clashes": clashes_out,
            "temporary_clash_removed": True,
        }

    def export_batch(
        self,
        spec: BatchExportSpec,
        source_files: list[str],
        output_dir: Path,
        macro_source: str,
    ) -> dict[str, Any]:
        self._require_connected()
        self.evaluate_vbs(macro_source, entry_point="Run")
        output_dir.mkdir(parents=True, exist_ok=True)

        exports: list[dict[str, Any]] = []
        used_targets: set[Path] = set()

        for src in source_files:
            src_key = src.lower()
            was_open = src_key in self._preexisting_paths or src_key in self._documents
            if not was_open:
                self._documents[src_key] = OpenDocumentInfo(
                    path=src, saved=True, owned_by_run=True
                )
                self._owned_paths.add(src_key)

            for fmt in spec.formats:
                fname = compute_export_filename(src, fmt, spec)
                target = output_dir / (fname + ".mock.txt")
                if target in used_targets or target.exists():
                    if spec.naming.collision_policy == "fail":
                        raise CatiaBackendError(
                            f"Export target collision detected for '{target}' under collision_policy='fail'."
                        )
                    if spec.naming.collision_policy == "rename":
                        counter = 1
                        while True:
                            candidate = output_dir / f"{Path(fname).stem}_{counter}{Path(fname).suffix}.mock.txt"
                            if candidate not in used_targets and not candidate.exists():
                                target = candidate
                                break
                            counter += 1
                used_targets.add(target)

                content = (
                    f"# Simulated CATIA V5 {fmt} Export (MockCatiaBackend)\n"
                    f"source={src}\n"
                    f"format={fmt}\n"
                    f"save_native_before_export={spec.save_native_before_export}\n"
                )
                target.write_text(content, encoding="utf-8")
                sha256 = hashlib.sha256(target.read_bytes()).hexdigest()
                exports.append(
                    {
                        "source": src,
                        "format": fmt,
                        "output": str(target),
                        "sha256": sha256,
                        "bytes": target.stat().st_size,
                    }
                )

            if not was_open:
                self._documents.pop(src_key, None)
                self._owned_paths.discard(src_key)

        return {
            "status": "OK",
            "simulated": True,
            "job": spec.name,
            "exports": exports,
        }

    def close_owned_documents(self) -> list[str]:
        self._require_connected()
        closed: list[str] = []
        for key in list(self._owned_paths):
            if key not in self._preexisting_paths:
                info = self._documents.pop(key, None)
                if info is not None:
                    closed.append(info.path)
            self._owned_paths.discard(key)
        return closed

    def disconnect(self) -> None:
        self._connected = False
