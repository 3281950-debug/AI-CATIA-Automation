# Security Policy

## Scope & Execution Safety Model

`AI-CATIA-Automation` generates CATIA V5 VBScript macros (`Function Run(app)`) and optionally evaluates them against a local Windows COM session (`CATIA.Application`). Because CATIA `SystemService.Evaluate` executes VBScript within the local desktop user context without an OS sandbox:

1. **Never execute untrusted macros or specs**: Only run YAML/JSON specs and generated `.vbs` files from trusted sources. Always inspect generated macros using `catiaauto plan` or `--dry-run` before running `--backend com`.
2. **Workspace sandboxing in MCP mode**: `catiaauto mcp serve --workdir <dir>` resolves and restricts all file paths inside `--workdir`, rejecting path traversal (`..` or absolute paths escaping the workspace).
3. **Read-only host probing**: `catiaauto doctor` opens Windows Registry keys strictly with `KEY_READ` and only attempts `GetActiveObject("CATIA.Application")` — it never modifies system configuration, installs software, or terminates processes.
4. **No secrets or credentials**: Do not store license server hostnames, internal network paths, or credentials inside specs or repository commits.

## Reporting a Vulnerability

If you discover a security issue (such as VBScript injection via unescaped spec fields or MCP path-traversal bypass), please open a private security advisory or contact the maintainers via the repository's security tab rather than posting exploit payloads publicly.
