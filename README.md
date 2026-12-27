# AI-CATIA-Automation

> **Release Status: `v0.1.0-alpha.1` (`0.1.0a1`) — Offline-Verified / Live-COM-Blocked Pre-Release**
>
> - **100% Verified Offline**: Pydantic v2 schemas, analytical geometry & Pappus volume engine, assembly AABB clash checker, CATIA V5 R20 VBScript macro codegen, deterministic stateful `MockCatiaBackend`, `catiaauto` CLI, and local stdio MCP server (40/40 automated tests passing across Linux/Windows CI).
> - **Live CATIA V5 COM Execution: `BLOCKED` on Author Host**: CATIA V5 is **not installed** on the authoring workstation. A genuine read-only COM probe recorded `HRESULT 0x800401F3` (`CO_E_CLASSSTRING` — ProgID `CATIA.Application` unregistered); see [docs/evidence/host_probe_evidence.json](docs/evidence/host_probe_evidence.json). Live COM execution awaits verification on a licensed CATIA V5 workstation.

**English** | [简体中文](README.zh-CN.md)

**AI-CATIA-Automation** is a declarative, safety-first automation platform for **CATIA V5** (part of the **PROJECT SYNAPSE** multi-domain engineering ecosystem). Instead of letting AI agents generate fragile ad-hoc COM scripts, it validates part, assembly, and batch-export YAML/JSON specifications offline with analytical geometry checks, emits deterministic CATIA V5 R20-compatible VBScript macros (`Function Run(app)`), and executes them over a clean backend protocol (`Win32CatiaBackend` for licensed Windows workstations, `MockCatiaBackend` for CI and offline simulation).

---

## Key Capabilities

| Layer | Module | Verification Status (`v0.1.0-alpha.1`) |
| --- | --- | --- |
| **Declarative Schemas** | `catia_automation.schemas` | Verified offline (`PartSpec`, `AssemblySpec`, `BatchExportSpec`, strict Pydantic v2 cross-checks) |
| **Analytical Geometry Validator** | `catia_automation.geometry_validator` | Verified offline (sketch closure, self-intersection, Pappus's Centroid Theorem revolved volumes, hole bounds/overlaps, fillet/chamfer limits, perturbation monotonicity, 3D AABB interference) |
| **CATIA V5 R20 VBScript Codegen** | `catia_automation.vbs_codegen` | Verified offline (shared sketch endpoints, `Shaft.RevoluteAxis` without `Set`, `SPAWorkbench` m³→mm³, `SPAWorkbench.Clashes` cleanup, `PrintToFile` PDF + `ActivePrinter` restore) |
| **Stateful Mock-COM Backend** | `catia_automation.com_backend.MockCatiaBackend` | Verified offline (session snapshots, document ownership isolation, perturbation-and-restore in `finally`, SHA-256 export manifests) |
| **Live Win32 COM Backend** | `catia_automation.com_backend.Win32CatiaBackend` | **BLOCKED on author host** (implemented to verified R20 COM conventions; requires licensed CATIA V5 workstation for live E2E sign-off) |
| **Read-Only Host Probe (`doctor`)** | `catia_automation.doctor` | Verified live on Windows 11 (`status: "BLOCKED"`, `HRESULT 0x800401F3`) and mocked across all states |
| **CLI (`catiaauto`) & MCP Server** | `catia_automation.cli`, `catia_automation.mcp_server` | Verified offline (SYNAPSE Platform Contract v2.0 JSON schemas, 6 workspace-sandboxed stdio MCP tools) |

---

## Honest Host Verification Evidence

Running `catiaauto doctor --json` on the Windows 11 authoring host produced [docs/evidence/host_probe_evidence.json](docs/evidence/host_probe_evidence.json):

```json
{
  "software": "catia",
  "available": false,
  "status": "BLOCKED",
  "version": null,
  "executable": null,
  "capabilities": [
    "schema_validation",
    "analytical_geometry_validation",
    "vbs_macro_generation",
    "mock_com_simulation",
    "batch_export_planning",
    "mcp_stdio_server"
  ],
  "diagnostics": {
    "progid": "CATIA.Application",
    "progid_registered": false,
    "com": {
      "pywin32_available": true,
      "attempted": true,
      "connected": false,
      "hresult": -2147221005,
      "hresult_hex": "0x800401F3"
    }
  }
}
```

When `--backend auto` or `--backend com` is requested on a host without CATIA V5, `catiaauto run` **never fabricates live execution** — it generates offline inspection artifacts (VBScript macro + geometry report) and exits with code `2` and `"status": "BLOCKED"`. Use `--backend mock` or `--dry-run` explicitly for offline simulation.

---

## Quick Start

### Installation

```bash
# Core offline engine (Linux, macOS, Windows)
pip install -e .

# With MCP stdio server support
pip install -e ".[mcp]"

# On a licensed Windows CATIA V5 workstation
pip install -e ".[win,mcp]"

# Development & testing tools
pip install -e ".[dev,mcp]"
```

### CLI Usage (`catiaauto`)

```bash
# 1. Probe host CATIA V5 COM registration (strictly read-only)
catiaauto doctor --json

# 2. Validate a parametric part specification offline
catiaauto validate examples/01_mounting_plate_4hole.yaml --json

# 3. Generate deterministic CATIA V5 R20 VBScript + analytical geometry report offline
catiaauto plan examples/03_flanged_shaft_hub.yaml --output runs/plan_hub --json

# 4. Run full deterministic mock-COM simulation (part, assembly, or batch export)
catiaauto run examples/01_mounting_plate_4hole.yaml --output runs/mock_plate --backend mock --json
catiaauto run examples/04_bolted_flange_assembly.yaml --output runs/mock_assy --backend mock --json
catiaauto batch-export examples/05_batch_export_job.yaml --output runs/mock_batch --backend mock --json

# 5. Execute against a running CATIA V5 session on a licensed Windows workstation
catiaauto run examples/01_mounting_plate_4hole.yaml --output runs/live_plate --backend com --json

# 6. Start the local stdio MCP server scoped to a workspace directory
catiaauto mcp serve --workdir ./examples
```

---

## Included Engineering Examples

| File | Spec Type | Highlights |
| --- | --- | --- |
| `examples/01_mounting_plate_4hole.yaml` | `part` | 160×120×14 mm AISI 1045 plate, 4 corner M10 through holes, central counterbore, R6 fillets, 3 perturbation drivers |
| `examples/02_l_bracket_gusset.yaml` | `part` | Al-6061-T6 L-profile structural bracket, weight-reduction pocket, 3 fastener holes, chamfer + fillet |
| `examples/03_flanged_shaft_hub.yaml` | `part` | Revolved flanged shaft hub (exact Pappus volume `202,714.41 mm³` pre-holes), explicit 3D Z axis (`Shaft.RevoluteAxis` without `Set`), 6-bolt circular pattern |
| `examples/04_bolted_flange_assembly.yaml` | `assembly` | 2-part assembly (`Fix` datum + `Coincidence` + `Contact`), `SPAWorkbench.Clashes` policy, zero penetration verified |
| `examples/05_batch_export_job.yaml` | `batch_export` | Batch export to `STEP`, `STL`, and `PDF` (`PrintToFile` + `ActivePrinter` restore), SHA-256 manifest, strict collision policy |

---

## Safety Guarantees for Live CATIA V5 Sessions

1. **Attach-Only COM**: Uses `win32com.client.GetActiveObject("CATIA.Application")` — never launches or kills `CNEXT.exe` and never modifies Windows Registry or CATIA installation settings.
2. **Document Ownership Tracking**: Snapshots open documents before and after every macro evaluation; closes **only** documents created or opened by the current run.
3. **Perturbation Restoration**: Parametric sensitivity verification restores baseline parameter values in a guaranteed `finally` / cleanup block.
4. **Native-First Delivery**: Always saves `.CATPart` / `.CATProduct` prior to derivative exports (`STEP`, `IGES`, `STL`, `PDF`, `PNG`).

---

## Documentation

- [Architecture & Verified R20 Patterns](docs/architecture.md)
- [Installation & Workstation Setup](docs/installation.md)
- [Live Host COM Probe Evidence](docs/evidence/host_probe_evidence.json)
- [Changelog](CHANGELOG.md) | [Security Policy](SECURITY.md) | [Contributing](CONTRIBUTING.md)

## License

MIT License — see [LICENSE](LICENSE).
