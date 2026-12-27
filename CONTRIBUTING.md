# Contributing to AI-CATIA-Automation

Contributions are welcome — especially **live CATIA V5 workstation verification reports** on licensed Windows hosts (V5R20, V5R21, V5-6R202x)!

## Development Workflow

1. Fork the repository and create a feature branch from `main`.
2. Install development dependencies in an isolated virtual environment:
   ```bash
   pip install -e ".[dev,mcp]"
   ```
3. Run the full offline quality gate before opening a pull request:
   ```bash
   ruff check src tests
   mypy src
   pytest -m "not live" -v
   python -m build
   ```

## Standards & Honesty Policy

- **Strict separation of offline vs. live tests**: Mark offline tests with `@pytest.mark.offline` and tests requiring a licensed CATIA V5 COM session with `@pytest.mark.live`. `pytest -m "not live"` must always pass 100% on Linux and Windows CI without CATIA installed.
- **No fabricated evidence**: Never commit mock outputs disguised as live CATIA V5 runs. If submitting live workstation verification evidence, include the sanitized output of `catiaauto doctor --json` and exact CATIA V5 release/service pack details.
- **No personal paths or proprietary assets**: Never commit user-specific paths, commercial CATIA binaries, license files, or proprietary customer CAD files.
