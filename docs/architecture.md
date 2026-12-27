# Architecture

`AI-CATIA-Automation` decouples engineering intent, geometric verification, CATIA V5 macro code generation, and COM session execution into four auditable layers:

```mermaid
flowchart LR
    YAML["Declarative YAML / JSON Spec<br/>(PartSpec / AssemblySpec / BatchExportSpec)"] --> SCH["schemas.py<br/>Pydantic v2 Validation"]
    SCH --> GEO["geometry_validator.py<br/>Analytical Geometry & Clash Engine"]
    GEO --> VBS["vbs_codegen.py<br/>CATIA V5 R20 VBScript Generator"]
    VBS --> MOD["modeling.py<br/>PartBuilder / AssemblyBuilder / BatchProcessor"]
    MOD --> MOCK["MockCatiaBackend<br/>Offline Stateful Simulator (CI)"]
    MOD --> WIN32["Win32CatiaBackend<br/>Live Attach-Only COM (Windows)"]
    CLI["cli.py (catiaauto)"] --> MOD
    MCP["mcp_server.py (stdio MCP)"] --> MOD
    DOC["doctor.py"] --> CLI
    DOC --> MCP
```

## Layer Responsibilities

1. **Declarative Schemas (`catia_automation.schemas`)**
   - Strict (`extra="forbid"`) Pydantic v2 models for parts, assemblies, and batch export jobs.
   - Enforces identifier hygiene, parameter min/max/perturbation bounds, sketch closure, hole subtype invariants, constraint arity, and cross-references between parameters, sketches, and features.

2. **Analytical Geometry Validator (`catia_automation.geometry_validator`)**
   - Evaluates 2D sketches (`rectangle`, `circle`, `l_profile`, `polygon`, `slot`) for zero-length segments, non-adjacent edge self-intersection, enclosed area, centroid, and bounding box.
   - Evaluates 3D solids (`Pad`, `Shaft`, `Pocket`, `Hole`, `EdgeFillet`, `Chamfer`):
     - Revolved solids (`Shaft`) use **Pappus's Centroid Theorem** ($V = \theta \cdot A \cdot r_c$) and verify the meridian profile never crosses its revolution axis.
     - Holes check bounding-box containment, wall margin, and hole-to-hole overlap.
     - Fillets and chamfers enforce `< 0.5 * min_edge` limits before touching CATIA.
     - Perturbation checks apply each parameter's `perturbation_delta` to a deep copy and confirm measurable geometric response.
   - Evaluates assemblies for grounded `Fix` datum, dangling references, and 3D world-space AABB clearances, contacts (`Conflict.Type = 1`), and penetrations (`Conflict.Type = 0`).

3. **Deterministic CATIA V5 R20 VBScript Codegen (`catia_automation.vbs_codegen`)**
   - Emits self-contained `Function Run(app)` macros executable via `app.SystemService.Evaluate(source, 0, "Run", (app,))`.
   - Embeds field-verified CATIA V5 R20 patterns:
     - Shared `Point2D` endpoints on closed sketch loops.
     - Explicit 3D revolution axis assigned **without `Set`**: `shaft.RevoluteAxis = part.CreateReferenceFromObject(axis3D)`.
     - Named parameters with explicit-unit formulas and unconditional restore after perturbation measurement.
     - `SPAWorkbench` volume read in `m³` and multiplied by `10^9` for `mm³`.
     - `SPAWorkbench.Clashes` (`ComputationType = 0`, `InterferenceType = 0`) with explicit removal of only the temporary clash object.
     - Native `.CATPart` / `.CATProduct` save prior to `ExportData` (`stp`, `igs`, `stl`) or `PrintToFile` (PDF with `ActivePrinter` restore) / `CaptureToFile` (PNG).

4. **Session-Safe Backends (`catia_automation.com_backend`)**
   - `Win32CatiaBackend`: Attach-only via `GetActiveObject("CATIA.Application")`, snapshots open documents before/after, and closes only documents owned by the current run.
   - `MockCatiaBackend`: Deterministic stateful in-memory session simulator for Linux/macOS/Windows CI and offline verification. Outputs clearly labeled `.mock.json` / `.mock.txt` artifacts so simulated outputs are never confused with native binary CATIA files.

5. **Control-Plane Interfaces (`cli.py`, `doctor.py`, `mcp_server.py`)**
   - Conforms to SYNAPSE Unified Adapter & CLI Contract v2.0 (`doctor`, `validate`, `plan`, `run`, `batch-export`, `mcp serve`).
   - Exposes 6 workspace-sandboxed stdio MCP tools compatible with both `mcp >= 2.0` (`MCPServer`) and `mcp 1.x` (`FastMCP`).
