# Installation & Workstation Setup

## Requirements

- **Python**: 3.10, 3.11, or 3.12 (64-bit Python required on Windows for 64-bit CATIA V5 COM)
- **Offline mode** (schema validation, geometry checks, VBScript generation, mock-COM simulation, MCP server): Linux, macOS, or Windows — **no CATIA installation required**.
- **Live COM mode**: Windows 10/11 (64-bit) with a licensed **CATIA V5** (e.g., V5R20+) installation and `pywin32`.

## Installing `ai-catia-automation`

```bash
# 1. Create and activate an isolated virtual environment
python -m venv .venv
# Linux/macOS:
source .venv/bin/activate
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1

# 2. Install base package (offline capabilities)
pip install -e .

# 3. Optional extras
pip install -e ".[mcp]"       # Local stdio MCP server
pip install -e ".[win,mcp]"   # Windows pywin32 COM + MCP server
pip install -e ".[dev,mcp]"   # pytest, ruff, mypy, build
```

## Verifying Host Capabilities (`catiaauto doctor`)

Run the read-only host probe before attempting live execution:

```bash
catiaauto doctor --json
```

Possible statuses:

| `status` | Meaning | Next Step |
| --- | --- | --- |
| `AVAILABLE` | Active `CATIA.Application` COM session detected | Ready for `catiaauto run ... --backend com` |
| `DEGRADED` | `CATIA.Application` is registered in Windows Registry, but CATIA V5 is not running (`0x800401E3`) | Launch CATIA V5 manually, then retry |
| `BLOCKED` | `CATIA.Application` is not registered on this host (`0x800401F3`) or `pywin32` is missing | Use `--backend mock` / `--dry-run`, or move to a licensed CATIA V5 workstation |
| `OFFLINE_ONLY` | Non-Windows OS (Linux / macOS) | Offline validation, codegen, and mock simulation are fully supported |

## Running Tests & Quality Checks

```bash
ruff check src tests
mypy src
pytest -m "not live" -v
python -m build
```
