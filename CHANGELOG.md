# Changelog

All notable changes to `AI-CATIA-Automation` are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0-alpha.1] - 2026-12-27

### Status
- **Offline-Verified / Live-COM-Blocked Pre-Release (`0.1.0a1`)**: All offline schemas, analytical geometry validation, CATIA V5 R20 VBScript generation, stateful `MockCatiaBackend`, `catiaauto` CLI, and stdio MCP server are verified by automated tests. Live CATIA V5 COM execution is honestly marked `BLOCKED` on the authoring host (`HRESULT 0x800401F3`; evidence recorded in `docs/evidence/host_probe_evidence.json`).

### Added
- `catia_automation.schemas`: Strict Pydantic v2 declarative models for `PartSpec`, `AssemblySpec`, `BatchExportSpec`, `DoctorReport`, `ValidationReport`, and `ExecutionResult`.
- `catia_automation.geometry_validator`: Analytical 2D sketch validator (closure, zero-length segment, self-intersection), Pappus's Centroid Theorem revolved volume engine, hole/pocket/fillet/chamfer bounds checking, perturbation sensitivity checks, and 3D assembly AABB clearance/contact/penetration detector.
- `catia_automation.vbs_codegen`: Deterministic CATIA V5 R20 VBScript macro generator (`Function Run(app)`) implementing verified R20 patterns (`Shaft.RevoluteAxis` without `Set`, shared sketch endpoints, `SPAWorkbench` m³→mm³, `SPAWorkbench.Clashes` cleanup, `PrintToFile` PDF with `ActivePrinter` restore).
- `catia_automation.com_backend`: `CatiaBackend` protocol, attach-only `Win32CatiaBackend` with document ownership tracking, and deterministic stateful `MockCatiaBackend`.
- `catia_automation.modeling`: `PartBuilder`, `AssemblyBuilder`, `BatchProcessor`, `plan_workflow`, and `run_workflow`.
- `catia_automation.doctor`: Read-only Windows Registry & COM `CATIA.Application` capability probe.
- `catia_automation.cli`: `catiaauto` CLI (`doctor`, `validate`, `plan`, `run`, `batch-export`, `mcp serve`).
- `catia_automation.mcp_server`: Workspace-sandboxed local stdio MCP server with 6 typed tools (compatible with `mcp >= 2.0` and `mcp 1.x`).
- 5 realistic engineering YAML examples (`examples/01_*.yaml` through `05_*.yaml`), 40 offline unit/integration tests, GitHub Actions CI (Ubuntu + Windows, Python 3.10 & 3.12), EN/ZH documentation, MIT license.
