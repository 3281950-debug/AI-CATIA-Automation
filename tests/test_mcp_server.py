"""Tests for local MCP server tool listing, workspace sandboxing, and invocation."""

from __future__ import annotations

import asyncio
import importlib.util
import shutil
from pathlib import Path

import pytest

from catia_automation.mcp_server import TOOL_NAMES, CatiaMcpToolbox, create_mcp_server

pytestmark = [pytest.mark.offline, pytest.mark.mcp]


def test_toolbox_direct_tools_and_sandbox(tmp_path: Path, examples_dir: Path) -> None:
    for fname in ("01_mounting_plate_4hole.yaml", "05_batch_export_job.yaml"):
        shutil.copy(examples_dir / fname, tmp_path / fname)

    tb = CatiaMcpToolbox(tmp_path)

    doc = tb.catia_doctor()
    assert doc["software"] == "catia"

    val = tb.catia_validate_spec("01_mounting_plate_4hole.yaml")
    assert val["valid"] is True

    geo = tb.catia_check_geometry("01_mounting_plate_4hole.yaml")
    assert geo["valid"] is True
    assert geo["metrics"]["estimated_volume_mm3"] > 250000.0

    macro = tb.catia_generate_macro("01_mounting_plate_4hole.yaml")
    assert macro["generated"] is True
    assert "Function Run(app)" in macro["macro_source"]

    sim = tb.catia_run_mock_simulation("01_mounting_plate_4hole.yaml")
    assert sim["status"] == "SUCCESS"
    assert sim["verification"]["simulated"] is True

    batch = tb.catia_plan_batch_export("05_batch_export_job.yaml")
    assert batch["valid"] is True
    assert len(batch["planned_exports"]) == 12

    # Sandbox must reject path traversal escaping workdir
    with pytest.raises(ValueError, match="outside MCP workspace"):
        tb.catia_validate_spec("../outside.yaml")


@pytest.mark.skipif(
    importlib.util.find_spec("mcp") is None,
    reason="Optional 'mcp' dependency is not installed",
)
def test_mcp_server_tool_listing_and_invocation(tmp_path: Path, examples_dir: Path) -> None:
    shutil.copy(
        examples_dir / "02_l_bracket_gusset.yaml",
        tmp_path / "02_l_bracket_gusset.yaml",
    )
    server = create_mcp_server(tmp_path)

    async def _exercise() -> None:
        tools = await server.list_tools()
        names = {t.name for t in tools}
        assert set(TOOL_NAMES).issubset(names)

        res = await server.call_tool("catia_doctor", {})
        assert res is not None

        res_geo = await server.call_tool(
            "catia_check_geometry",
            {"spec_path": "02_l_bracket_gusset.yaml"},
        )
        assert res_geo is not None

    asyncio.run(_exercise())
