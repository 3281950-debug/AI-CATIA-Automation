# AI-CATIA-Automation

> **版本状态：`v0.1.0-alpha.1` (`0.1.0a1`) — 离线全链路验证通过 / 实机 CATIA COM 受阻预发布版**
>
> - **离线能力 100% 验证通过**：Pydantic v2 声明式建模规范、解析几何与 Pappus 旋转体积校验引擎、装配体 AABB 干涉检测、CATIA V5 R20 兼容 VBScript 宏代码生成、有状态 `MockCatiaBackend`、`catiaauto` 命令行工具与本地 stdio MCP 服务（40 项离线自动化测试全部通过）。
> - **实机 CATIA V5 COM 执行状态：`BLOCKED`（作者开发主机未安装 CATIA V5）**：在作者 Windows 11 主机上执行真实只读 COM 探针返回 `HRESULT 0x800401F3`（`CO_E_CLASSSTRING` — `CATIA.Application` ProgID 未注册），真实探针证据保存在 [docs/evidence/host_probe_evidence.json](docs/evidence/host_probe_evidence.json)。实机 COM 端到端验证需在已安装正版授权 CATIA V5 的 Windows 工作站上完成。

[English](README.md) | **简体中文**

**AI-CATIA-Automation** 是 **PROJECT SYNAPSE** 工业自动化生态中面向 **CATIA V5** 的声明式、安全优先的自动化工程平台。项目摒弃不可控的临场 COM 脚本拼接，采用“**离线几何校验 → 确定性 R20 VBScript 宏生成 → 可切换后端执行（实机 COM / 离线 Mock）**”架构，提供标准化 CLI (`catiaauto`) 与本地 stdio MCP 服务。

---

## 核心功能模块

| 层级 | 模块 | 验证状态 (`v0.1.0-alpha.1`) |
| --- | --- | --- |
| **声明式规范** | `catia_automation.schemas` | 离线已验证（`PartSpec`、`AssemblySpec`、`BatchExportSpec`，Pydantic v2 严格交叉引用校验） |
| **离线解析几何引擎** | `catia_automation.geometry_validator` | 离线已验证（草图闭合/自交/零长边检测、Pappus 质心定理精确旋转体积、孔边界与重叠校验、倒圆/倒角极限检测、参数微扰单调性验证、装配体三维 AABB 间隙/接触/穿透检测） |
| **CATIA V5 R20 宏生成** | `catia_automation.vbs_codegen` | 离线已验证（共享闭合端点、`Shaft.RevoluteAxis` 不带 `Set` 赋值、`SPAWorkbench` m³→mm³ 体积换算、`SPAWorkbench.Clashes` 临时干涉清理、`PrintToFile` PDF 打印并恢复 `ActivePrinter`） |
| **有状态 Mock-COM 后端** | `catia_automation.com_backend.MockCatiaBackend` | 离线已验证（会话快照、文档所有权隔离、参数微扰与 `finally` 恢复、SHA-256 导出清单） |
| **实机 Win32 COM 后端** | `catia_automation.com_backend.Win32CatiaBackend` | **开发主机 BLOCKED**（按 R20 验证规范实现；待授权 CATIA V5 工作站实机签收） |
| **只读主机探针 (`doctor`)** | `catia_automation.doctor` | 已在 Windows 11 实机采集 `BLOCKED / 0x800401F3` 真实证据，并覆盖全状态单元测试 |
| **CLI 与 MCP 服务** | `catia_automation.cli`, `catia_automation.mcp_server` | 离线已验证（遵循 SYNAPSE Platform Contract v2.0 JSON 协议，提供 6 个工作区沙箱 MCP 工具） |

---

## 诚实透明的主机实测证据

在作者 Windows 11 主机运行 `catiaauto doctor --json` 采集的真实输出保存在 [docs/evidence/host_probe_evidence.json](docs/evidence/host_probe_evidence.json)：

- `status`: `"BLOCKED"`，`available`: `false`
- 注册表 `HKCR\CATIA.Application\CLSID` 与 `HKLM\SOFTWARE\Classes\CATIA.Application\CLSID` 均为 `null`
- `win32com.client.GetActiveObject("CATIA.Application")` 实测返回 `HRESULT 0x800401F3`（`-2147221005`，无效的类字符串）

当用户在未安装 CATIA V5 的主机上执行 `catiaauto run --backend auto` 或 `--backend com` 时，程序**绝不伪造实机成功结果**，而是诚实返回退出码 `2` 与 `"status": "BLOCKED"`（同时保留离线生成的 VBScript 与几何报告以供审阅）。如需离线仿真，请显式指定 `--backend mock` 或 `--dry-run`。

---

## 快速开始

### 安装

```bash
# 基础离线引擎（支持 Linux / macOS / Windows）
pip install -e .

# 启用本地 MCP 服务
pip install -e ".[mcp]"

# 在已安装 CATIA V5 的 Windows 工作站启用 pywin32 COM 支持
pip install -e ".[win,mcp]"

# 开发与测试依赖
pip install -e ".[dev,mcp]"
```

### 常用命令行示例

```bash
# 1. 只读探测本机 CATIA V5 COM 注册与活跃会话状态
catiaauto doctor --json

# 2. 离线校验零件/装配体/批量导出规范
catiaauto validate examples/01_mounting_plate_4hole.yaml --json

# 3. 离线生成 CATIA V5 R20 VBScript 宏与解析几何报告
catiaauto plan examples/03_flanged_shaft_hub.yaml --output runs/plan_hub --json

# 4. 运行确定性 Mock-COM 全流程仿真（零件、装配体、批量导出）
catiaauto run examples/01_mounting_plate_4hole.yaml --output runs/mock_plate --backend mock --json
catiaauto run examples/04_bolted_flange_assembly.yaml --output runs/mock_assy --backend mock --json
catiaauto batch-export examples/05_batch_export_job.yaml --output runs/mock_batch --backend mock --json

# 5. 在已启动 CATIA V5 的授权 Windows 工作站执行实机建模
catiaauto run examples/01_mounting_plate_4hole.yaml --output runs/live_plate --backend com --json

# 6. 启动限定工作区目录的本地 stdio MCP 服务
catiaauto mcp serve --workdir ./examples
```

---

## 内置工程示例 (`examples/`)

| 示例文件 | 类型 | 工程亮点 |
| --- | --- | --- |
| `01_mounting_plate_4hole.yaml` | 零件 | 160×120×14 mm 45号钢安装板、4×M10 通孔、中心沉头孔、R6 外立边圆角与 3 组参数微扰驱动 |
| `02_l_bracket_gusset.yaml` | 零件 | 6061-T6 铝合金 L 型结构支架、减重凹槽、3 个安装孔、倒角与圆角过渡 |
| `03_flanged_shaft_hub.yaml` | 零件 | 法兰轴套回转体（Pappus 精确体积 `202,714.41 mm³`）、显式 3D Z 旋转轴（`Shaft.RevoluteAxis` 无 `Set`）、6 孔法兰分布圆 |
| `04_bolted_flange_assembly.yaml` | 装配体 | 双零件法兰装配体（`Fix` 基准固定 + `Coincidence` 同轴 + `Contact` 贴合）与 `SPAWorkbench.Clashes` 零穿透验证 |
| `05_batch_export_job.yaml` | 批量导出 | 批量导出 `STEP`、`STL`、`PDF`（`PrintToFile` 并恢复 `ActivePrinter`），附带 SHA-256 校验清单与命名冲突保护 |

---

## 实机运行安全红线

1. **仅附着现有会话**：仅通过 `GetActiveObject("CATIA.Application")` 附着运行中的 CATIA 会话，绝不强杀 `CNEXT.exe`，绝不修改 Windows 注册表或 CATIA 安装配置。
2. **文档所有权隔离**：执行前后记录文档快照，清理阶段仅关闭本次运行新建或打开的文档，绝不关闭用户原有文档。
3. **参数微扰必恢复**：灵敏度验证后通过 `finally` / 错误保护块确保参数恢复至基准值。
4. **先保存原生再导出衍生格式**：先执行 `.CATPart` / `.CATProduct` 原生保存，再生成 `STEP`/`IGES`/`STL`/`PDF`/`PNG`。

---

## 更多文档

- [系统架构与 R20 验证模式](docs/architecture.md)
- [安装与工作站配置指南](docs/installation.md)
- [实机 COM 探针原始证据](docs/evidence/host_probe_evidence.json)
- [更新日志](CHANGELOG.md) | [安全策略](SECURITY.md) | [贡献指南](CONTRIBUTING.md)

## 开源协议

基于 MIT License 开源，详见 [LICENSE](LICENSE)。
