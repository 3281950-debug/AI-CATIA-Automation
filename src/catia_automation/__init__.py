"""AI-CATIA-Automation: Declarative CATIA V5 automation, offline geometry validation,
VBScript R20 code generation, mock/live COM execution, CLI, and MCP server.
"""

from catia_automation.schemas import (
    AssemblySpec,
    BatchExportSpec,
    DoctorReport,
    ExecutionResult,
    PartSpec,
    ValidationReport,
    load_spec,
)

__version__ = "0.1.0a1"

__all__ = [
    "AssemblySpec",
    "BatchExportSpec",
    "DoctorReport",
    "ExecutionResult",
    "PartSpec",
    "ValidationReport",
    "__version__",
    "load_spec",
]
