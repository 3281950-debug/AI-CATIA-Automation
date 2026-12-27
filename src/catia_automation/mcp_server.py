"""Local stdio MCP server exposing typed CATIA V5 automation tools."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

from catia_automation.com_backend import MockCatiaBackend
from catia_automation.doctor import run_doctor
from catia_automation.geometry_validator import compute_export_filename, validate_spec
from catia_automation.modeling import (
    AssemblyBuilder,
    BatchProcessor,
    PartBuilder,
    resolve_batch_sources,
)
from catia_automation.schemas import (
    AssemblySpec,
    BatchExportSpec,
    PartSpec,
    load_spec,
)
from catia_automation.vbs_codegen import (
    generate_assembly_macro,
    generate_batch_export_macro,
    generate_part_macro,
)

TOOL_NAMES: tuple[str, ...] = (
    "catia_doctor",
    "catia_validate_spec",
    "catia_generate_macro",
    "catia_check_geometry",
    "catia_run_mock_simulation",
    "catia_plan_batch_export",
)


class CatiaMcpToolbox:
    """Workspace-scoped implementation of all CATIA automation MCP tools."""

    def __init__(self, workdir: str | Path) -> None:
        self.workdir = Path(workdir).resolve()
        self.workdir.mkdir(parents=True, exist_ok=True)

    def _resolve_in_workdir(self, raw_path: str, *, must_exist: bool = False) -> Path:
        candidate = Path(raw_path)
        resolved = (
            candidate.resolve()
            if candidate.is_absolute()
            else (self.workdir / candidate).resolve()
        )
        try:
            resolved.relative_to(self.workdir)
        except ValueError as exc:
            raise ValueError(
                f"Path '{raw_path}' resolves outside MCP workspace '{self.workdir}'."
            ) from exc
        if must_exist and not resolved.exists():
            raise FileNotFoundError(f"File not found in workspace: {resolved}")
        return resolved

    def catia_doctor(self) -> dict[str, Any]:
        """Run read-only CATIA V5 host COM & registry capability probe."""
        return run_doctor().model_dump()

    def catia_validate_spec(self, spec_path: str) -> dict[str, Any]:
        """Validate a CATIA part, assembly, or batch-export YAML/JSON spec offline."""
        path = self._resolve_in_workdir(spec_path, must_exist=True)
        spec = load_spec(path)
        return validate_spec(spec).model_dump()

    def catia_generate_macro(
        self, spec_path: str, output_dir: str | None = None
    ) -> dict[str, Any]:
        """Generate a deterministic CATIA V5 R20 VBScript macro from a declarative spec."""
        path = self._resolve_in_workdir(spec_path, must_exist=True)
        spec = load_spec(path)
        validation = validate_spec(spec)
        if not validation.valid:
            return {
                "generated": False,
                "spec_type": spec.spec_type,
                "spec_name": spec.name,
                "validation": validation.model_dump(),
            }

        out_dir = (
            self._resolve_in_workdir(output_dir)
            if output_dir is not None
            else (self.workdir / "generated_macros" / spec.name).resolve()
        )
        out_dir.mkdir(parents=True, exist_ok=True)

        if isinstance(spec, PartSpec):
            macro = generate_part_macro(spec, out_dir / f"{spec.name}.CATPart")
        elif isinstance(spec, AssemblySpec):
            macro = generate_assembly_macro(spec, out_dir / f"{spec.name}.CATProduct")
        else:
            sources = resolve_batch_sources(spec, base_dir=path.parent)
            macro = generate_batch_export_macro(spec, sources, out_dir)

        macro_path = out_dir / f"{spec.name}.vbs"
        macro_path.write_text(macro, encoding="utf-8")
        return {
            "generated": True,
            "spec_type": spec.spec_type,
            "spec_name": spec.name,
            "macro_path": str(macro_path),
            "macro_sha256": hashlib.sha256(macro.encode("utf-8")).hexdigest(),
            "line_count": len(macro.splitlines()),
            "macro_source": macro,
        }

    def catia_check_geometry(self, spec_path: str) -> dict[str, Any]:
        """Run analytical geometry, volume/mass, perturbation sensitivity, or clash validation."""
        path = self._resolve_in_workdir(spec_path, must_exist=True)
        spec = load_spec(path)
        report = validate_spec(spec)
        return {
            "spec_type": report.spec_type,
            "spec_name": report.spec_name,
            "valid": report.valid,
            "error_count": sum(1 for i in report.issues if i.severity == "error"),
            "warning_count": sum(1 for i in report.issues if i.severity == "warning"),
            "issues": [i.model_dump() for i in report.issues],
            "metrics": report.metrics,
        }

    def catia_run_mock_simulation(
        self, spec_path: str, output_dir: str | None = None
    ) -> dict[str, Any]:
        """Execute a full deterministic MockCatiaBackend simulation (offline-verified, non-live)."""
        path = self._resolve_in_workdir(spec_path, must_exist=True)
        spec = load_spec(path)
        out_dir = (
            self._resolve_in_workdir(output_dir)
            if output_dir is not None
            else (self.workdir / "mock_runs" / spec.name).resolve()
        )
        backend = MockCatiaBackend()
        if isinstance(spec, PartSpec):
            res = PartBuilder(backend).build(spec, out_dir)
        elif isinstance(spec, AssemblySpec):
            res = AssemblyBuilder(backend).build(spec, out_dir)
        else:
            res = BatchProcessor(backend).execute(spec, out_dir, base_dir=path.parent)
        return res.model_dump()

    def catia_plan_batch_export(
        self, spec_path: str, output_dir: str | None = None
    ) -> dict[str, Any]:
        """Validate and plan a CATIA batch export job including naming, collisions, and VBScript."""
        path = self._resolve_in_workdir(spec_path, must_exist=True)
        spec = load_spec(path)
        if not isinstance(spec, BatchExportSpec):
            raise ValueError(
                f"Expected spec_type='batch_export', got '{spec.spec_type}' from '{spec_path}'."
            )
        validation = validate_spec(spec)
        sources = resolve_batch_sources(spec, base_dir=path.parent)
        out_dir = (
            self._resolve_in_workdir(output_dir)
            if output_dir is not None
            else (self.workdir / "batch_plans" / spec.name).resolve()
        )
        out_dir.mkdir(parents=True, exist_ok=True)
        planned_files: list[dict[str, str]] = []
        for src in sources:
            for fmt in spec.formats:
                planned_files.append(
                    {
                        "source": src,
                        "format": fmt,
                        "target": str(out_dir / compute_export_filename(src, fmt, spec)),
                    }
                )
        macro = generate_batch_export_macro(spec, sources, out_dir)
        macro_path = out_dir / f"{spec.name}_batch_export.vbs"
        macro_path.write_text(macro, encoding="utf-8")
        return {
            "valid": validation.valid,
            "job_name": spec.name,
            "source_files": sources,
            "planned_exports": planned_files,
            "macro_path": str(macro_path),
            "issues": [i.model_dump() for i in validation.issues],
        }


def _create_server_instance() -> Any:
    """Instantiate MCPServer (mcp>=2) or FastMCP (mcp<2) transparently."""
    try:
        from mcp.server.mcpserver import MCPServer

        return MCPServer(
            name="ai-catia-automation",
            instructions=(
                "CATIA V5 declarative automation, offline analytical geometry validation, "
                "R20 VBScript generation, and stateful mock-COM simulation tools."
            ),
        )
    except ImportError:
        import importlib

        fastmcp_mod = importlib.import_module("mcp.server.fastmcp")
        fastmcp_cls = fastmcp_mod.FastMCP
        return fastmcp_cls(name="ai-catia-automation")


def create_mcp_server(workdir: str | Path) -> Any:
    """Create and configure the local stdio MCP server bound to ``workdir``."""
    toolbox = CatiaMcpToolbox(workdir)
    server = _create_server_instance()

    def _register(fn: Callable[..., dict[str, Any]], name: str, description: str) -> None:
        server.tool(name=name, description=description)(fn)

    # Register typed tool functions directly so JSON schemas match argument signatures
    _register(
        toolbox.catia_doctor,
        "catia_doctor",
        "Probe host Windows COM registration and active CATIA.Application availability (read-only).",
    )
    _register(
        toolbox.catia_validate_spec,
        "catia_validate_spec",
        "Validate a CATIA part, assembly, or batch-export YAML/JSON spec offline.",
    )
    _register(
        toolbox.catia_generate_macro,
        "catia_generate_macro",
        "Generate a deterministic CATIA V5 R20 VBScript macro (Function Run(app)) for a spec.",
    )
    _register(
        toolbox.catia_check_geometry,
        "catia_check_geometry",
        "Run analytical geometry checks, volume/mass estimation, perturbation checks, or clash detection.",
    )
    _register(
        toolbox.catia_run_mock_simulation,
        "catia_run_mock_simulation",
        "Run a deterministic stateful MockCatiaBackend simulation (offline-verified, clearly labeled non-live).",
    )
    _register(
        toolbox.catia_plan_batch_export,
        "catia_plan_batch_export",
        "Plan a CATIA batch export job (STEP/IGES/STL/PDF/PNG), check collisions, and emit VBScript.",
    )
    return server


def serve_stdio(workdir: str | Path) -> None:
    """Start the MCP server over stdio transport."""
    server = create_mcp_server(workdir)
    server.run(transport="stdio")
