# Desense 自动化测试平台（PC 端）

Nothing Desense 实验室 **PC 中控台**，手机端使用 **EMCTestTool APK**，PC 端整合自 `desense-test-tool` 并改造手机控制层。

**新人/同事接手**：请先读 [`HANDOFF.md`](./HANDOFF.md)（现状、启动、雷区、Phase4 下一步）。

## 架构

```
platform/
├── backend/          FastAPI + SQLAlchemy + 测试引擎 + CMW500 驱动
├── frontend/         React + Ant Design + ECharts
├── config/           instruments.yaml、test_plans/*.yaml
└── src/desense_platform/   早期 CLI/Flask POC（保留，可选）
```

**手机控制（已改造）**

| 旧项目 | 本项目 |
|--------|--------|
| `com.desense.test.*` 广播 / shell 点坐标 | `com.emc.test.START/STOP` → EMC APK |
| 多场景 shell 拼凑 | `TestModule` 单场景：`cpu_stress`, `music`, `rear_camera` 等 |

YAML `phone_state` 自动映射 module_id；也可显式写 `emc_module: front_camera`。

## 启动（推荐）

```powershell
cd C:\Users\james.wang\EMCTestTool
.\scripts\start_desense_platform.ps1
```

或双击 `scripts\start_desense_platform.bat`

会打开浏览器：**http://127.0.0.1:8000**（前后端同一端口，无需 5173）

首次启动会自动 `npm run build`，约 1–2 分钟。

### 常见启动问题：8000 端口占用

如果启动日志出现 `WinError 10048`，说明 `127.0.0.1:8000` 已被旧进程占用。

```powershell
netstat -ano | findstr :8000
taskkill /PID <LISTENING_PID> /F
.\scripts\start_desense_platform.ps1
```

注意：应结束 `LISTENING` 行对应的 PID，不是 `TIME_WAIT`。

### 快速确认是否连接到新服务

启动后访问：

- `http://127.0.0.1:8000/api/health`

期望返回：

- `status: ok`
- `version: 0.2.0`
- `build_marker: phase3-closed-v1`
- `phases.phase3_search_engine: closed`（见 `config/phase_status.yaml`）

Dashboard 页也会显示同样的健康标识，若显示红色说明后端未连通或前端连到了旧实例。

## 前置条件

1. 手机安装 `com.emc.testtool` APK 并授权 `WRITE_SECURE_SETTINGS`
2. `adb devices` 可见设备
3. Node.js 18+（前端）、Python 3.10+（后端）

## 页面功能（来自旧项目 UI）

| 页面 | 功能 |
|------|------|
| Dashboard | 设备/仪表/运行记录总览 |
| Test Config | 测试计划与执行 |
| Live Monitor | SSE 实时进度 |
| Results | 结果查看、Desense 对比 |
| Compare | 多轮对比 |

## 仪表

编辑 `config/instruments.yaml`，默认含 CMW500 模拟模式，无硬件可跑通流程。

### MT8821C（已接入）

- 推荐使用 Raw Socket：`192.168.20.4:56001`
- 端口下发行尾建议 `\r\n`（已在配置里设置）
- 后端新增 `mt8821c` 驱动，支持：
  - `*IDN?` 联机健康检查
  - LTE 基础流程骨架（可逐步补齐实验室命令）
- 支持 `scpi_profile` 配置化命令模板（建议逐台仪表固化）

`config/instruments.yaml` 示例：

```yaml
mt8821_lte:
  instrument_type: mt8821c
  transport:
    type: tcpip_raw
    host: "192.168.20.4"
    port: 56001
    write_terminator: "\r\n"
  scpi_profile:
    set_band:
      - "CONFigure:LTE:SIGN:BAND {band}"
```

新增模板：`config/test_plans/lte_mt8821c_rear_camera.yaml`

## Step1 单点验收（配置驱动）

Step1 验收脚本已改为配置驱动，推荐使用新入口：

```powershell
cd C:\Users\james.wang\EMCTestTool\platform\backend
.\.venv\Scripts\python.exe ..\..\scripts\accept_step1_single_point.py --profile b3_m_step1
```

- 配置文件：`config/acceptance_step1.yaml`
- 支持参数：
  - `--profile`：选择验收 profile（如 `b3_m_step1` / `b1_step1`）
  - `--band`：临时覆盖 profile 频段
  - `--runs`：临时覆盖连续轮次
- 兼容入口仍保留：`scripts/accept_step1_band3.py`

Start Call 定点诊断也复用同一套 profile：

```powershell
cd C:\Users\james.wang\EMCTestTool\platform\backend
.\.venv\Scripts\python.exe ..\..\scripts\diag_start_call.py --profile b3_m_step1
```

Phase1 Driver 关门验收（Band3 三轮）：

```powershell
cd C:\Users\james.wang\EMCTestTool\platform\backend
.\.venv\Scripts\python.exe ..\..\scripts\accept_phase1_driver_band3.py --profile b3_m_step1 --runs 3
```

说明：
- 脚本会检查 Phase1 API 清单是否齐全（含 `save_screen`）
- 门禁：驻网成功、Start Call 进入 Connected、BLER 读数有效
- `save_screen` 依赖 `instruments.yaml -> scpi_profile.save_screen` 模板；未配置时会提示并跳过截图，不影响其余门禁

## 测试计划

`config/test_plans/lte_quick_check.yaml` — 快速 LTE 回归  
`config/test_plans/full_desense.yaml` — 完整频段

## Phase2 配置系统（标准入口）

V1.0 标准配置入口：

- `config/band.yaml`（Band 的 L/M/H、带宽）
- `config/instrument.yaml`（LOSS/MCC/MNC/SIM 固定项）

当前实现已优先读取这两份文件；旧配置（`band_checklist_nt.yaml`、`lab_system.yaml`）仅作为兼容回退。

Phase2 关门验收命令：

```powershell
cd C:\Users\james.wang\EMCTestTool\platform\backend
.\.venv\Scripts\python.exe ..\..\scripts\accept_phase2_config_system.py --instrument-id mt8821_lte --band B3
```

通过标准：
- 配置校验通过（schema 合法）
- `build_instrument_setup` 输出与 `band.yaml` / `instrument.yaml` 对齐
- 修改 YAML 后无需改代码可直接生效

## Phase3 探底引擎（SearchEngine）— ✅ 已关门（2026-07-10）

**关门证据**：稳定性会话 `64e64dd4-1037-4aad-9ce0-b738b27a7202`（B3 ×10，10/10 成功，spread 2.3 dB，门限 2.0 dB 已人工豁免）。状态见 `config/phase_status.yaml`。

**关门定义（两层）：**

| 层级 | 含义 | 验收 |
|---|---|---|
| **核心** | 单信道 E2E 自动探底 | 手机+仪表+SearchEngine → `{sensitivity, bler}` |
| **稳定性** | 同信道连续 10 次 | spread ≤ 2 dB |

核心模块：
- `app/test_engine/channel_runner.py` — **E2E 编排（Phase3 主入口）**
- `app/test_engine/search/engine.py` — Linear / Binary / Fine 探底

### UI（推荐）

```
http://127.0.0.1:8000/lab
```

1. 连接仪表，填写手机 serial
2. 点 **「单信道自动探底」**（约 3~8 分钟）→ 输出 `{sensitivity, bler}` + 曲线
3. （可选）**「稳定性验收」** 10 次后台跑，判读页看进度

### 命令行

```powershell
cd C:\Users\james.wang\EMCTestTool\platform\backend
# Phase3 核心：单信道 E2E（必过）
.\.venv\Scripts\python.exe ..\..\scripts\accept_phase3_single_channel.py --profile b3_m_step1 --phone-serial <serial>
# Phase3 稳定性：10 次
.\.venv\Scripts\python.exe ..\..\scripts\accept_phase3_search_engine.py --profile b3_m_step1 --runs 10 --phone-serial <serial>
```

### Phase1 与 Phase3 关系

- **Phase1**：仪表驱动能驻网、起呼、读 BLER（不含自动探底）
- **Phase3**：在 Phase1 之上封装 **全自动单信道灵敏度测试**（含手机 ADB）

## Phase4 数据层（边测边存）— 进行中

SQLite 为 **source of truth**（`desense_test.db`），每测完一个功率点立即 `INSERT` + `COMMIT`：

| 表 | 用途 |
|---|---|
| `test_runs` / `task_records` | 任务批次 / 最小执行单元 |
| `search_log` | L1 探底原始点（逐点落库） |
| `test_results` | L2 单 Task 最终结果 |
| `event_log` | recovery / system / scenario 事件 |

Lab 单信道 E2E 自动写入 DB，API 响应含 `test_run_id`、`task_record_id`。

导出（从 DB 查询，非内存缓存）：

```text
GET /api/export/run/{test_run_id}/search_log.csv
GET /api/export/task/{task_record_id}/search_log.csv
GET /api/lab/tasks/{task_record_id}/search-log   # JSON 轮询实时曲线
GET /api/lab/runs/{test_run_id}/status             # 任务账本
GET /api/lab/runs/resumable                        # 可续测批次
POST /api/lab/runs/{test_run_id}/resume            # 断点续测
```

通过标准：
- 单信道连续 10 次探底成功
- 每次输出 `{sensitivity, bler}`
- 灵敏度波动 <= 2.0 dB（可用 `--max-spread-db` 调整）

恢复策略（`settings.recovery_profile`）：

- `default`：平衡型恢复，适合日常回归
- `conservative`：动作更轻、等待更长，适合稳定性验证
- `aggressive`：动作更重、恢复更快，适合夜间无人值守压测

场景示例（可加 `emc_module` 覆盖自动映射）：

```yaml
scenarios:
  - name: camera_preview
    display_name: "后摄录像"
    phone_state:
      emc_module: rear_camera
```

## 早期 CLI（可选）

```powershell
cd platform
.\.venv\Scripts\Activate.ps1
desense run --dry-run
desense ui   # 简易 Flask UI，已被 React 中控台取代
```

## 路线图

- [x] 整合 FastAPI + React UI
- [x] 手机控制改接 EMC APK
- [x] Phase3 单信道 E2E 探底 + SearchEngine（已关门）
- [ ] Phase4 多信道 / 测试计划编排
- [ ] 测试计划 UI 导入 EMCTestTool 11 场景模板
- [ ] MQTT / 多机（Phase 5）
