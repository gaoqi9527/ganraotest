# Desense 平台开发交接文档

> 更新日期：2026-07-14  
> 项目：`EMCTestTool` / `platform`（PC 中控台 + MT8821C + Android ADB）  
> 目标读者：接手 Phase4+ 的同事（约 0.5～1 天可独立跑通）

---

## 1. 一句话现状

**单信道自动探底已闭环（Phase1～3 已关门）。**  
当前主线是 **Phase4：以 SQLite 为真相源的边测边存 + Task + 断点续测**，为 12 小时无人值守打底。  
优先级（不要反）：

```text
数据安全 > Recovery > 算法优化 > 场景功能
```

---

## 2. 环境与启动（第一天必做）

### 2.1 前置

| 项 | 说明 |
|---|---|
| Python | 3.10+（后端 venv 在 `platform/backend/.venv`） |
| Node.js | 18+（前端构建） |
| ADB | `adb devices` 可见测试机 |
| 手机 | 安装 `com.emc.testtool`，并授权 `WRITE_SECURE_SETTINGS` |
| 仪表 | MT8821C Raw Socket（见 `config/instruments.yaml`） |

### 2.2 启动平台

```powershell
cd <repo>\EMCTestTool
.\scripts\start_desense_platform.ps1
```

- URL：http://127.0.0.1:8000  
- 健康检查：http://127.0.0.1:8000/api/health  

期望字段示例：

- `build_marker`: `phase4-data-layer-v2`（以后缀为准；若为旧 marker，说明连到了旧进程）
- `phases.phase1_driver` / `phase2_config` / `phase3_search_engine`: `closed`

8000 被占用：

```powershell
netstat -ano | findstr :8000
taskkill /PID <LISTENING_PID> /F
.\scripts\start_desense_platform.ps1
```

### 2.3 实验室关键配置

| 文件 | 用途 |
|---|---|
| `platform/config/instruments.yaml` | 仪表 IP/端口、SCPI、灵敏度门限（如 `min_tx_power_dbm`） |
| `platform/config/instrument.yaml` | LOSS / MCC / MNC / SIM |
| `platform/config/band.yaml` | Band L/M/H、带宽 |
| `platform/config/acceptance_step1.yaml` | 验收 profile（如 `b3_m_step1`） |
| `platform/config/phase_status.yaml` | Phase 关门状态与证据 |
| `platform/config/recovery.yaml` | Recovery L1～L5 策略 |

当前实验室常见值（以现场实际为准，交接时请当面确认）：

- 仪表：`192.168.20.4:56002`（Phone2）
- 示例手机 serial：`00360365F000034`
- B3 中信道：DL `1575` / UL `19575`

---

## 3. 阶段进度

| Phase | 内容 | 状态 |
|---|---|---|
| 1 Driver | MT8821C 驻网 / 起呼 / 读 BLER | ✅ 已关门 |
| 2 配置系统 | `band.yaml` + `instrument.yaml` | ✅ 已关门 |
| 3 SearchEngine | 单信道 E2E 探底 | ✅ 已关门（2026-07-10） |
| 4 数据层 | SQLite 边测边存 / Task / 续测 / 导出 | 🔄 **进行中（你的主战场）** |
| 5+ | Band LMH → 全 Band → 场景 / MQTT | 未开始 |

Phase3 关门证据会话：`64e64dd4-1037-4aad-9ce0-b738b27a7202`  
（B3×10，10/10 成功，spread 2.3 dB，较 2.0 dB 门限已人工豁免；功能闭环优先于波动微调）

---

## 4. 架构要点（必须理解）

### 4.1 两条路径，别搞混

| 路径 | 入口 | 作用 |
|---|---|---|
| **Lab / Phase3 主路径** | UI `/lab` 或 `channel-sensitivity` API | 日常验收、单信道 E2E |
| **Sequencer 旧正式路径** | Test Plan / `test_runs` | 多 Band/场景编排（更早设计，Lab 未完全统一） |

近期目标：**以 SQLite Task 账本统一**，不要再扩展「只写 JSON、最后一次性导出」的模式。

### 4.2 两套存储

| 存储 | 路径 | 角色 |
|---|---|---|
| **主存储** | `platform/backend/desense_test.db` | Source of truth；每点 `COMMIT` |
| 旁路快照 | `platform/data/lab_sessions/*.json` | Lab 判读页兼容；可保留，勿当唯一真相 |

三级数据：

1. **L1** `search_log`：每个功率点（BLER / stage / TXPWR / CALLSTATIC…）  
2. **L2** `test_results`：单 Task 灵敏度结果  
3. **L3** `desense_db`：非 reference 相对 reference 差值（idle 参考任务本身不写 desense）

### 4.3 核心代码地图

```text
platform/backend/app/
├── api/lab.py                 # Lab API：E2E / Phase3×10 / resume / search-log
├── api/export.py              # CSV / Excel 导出
├── test_engine/
│   ├── channel_runner.py      # 单信道 E2E 编排（手机→仪表→探底）
│   ├── search/engine.py       # Linear / Binary / Fine
│   ├── recovery.py            # Recovery Engine L1～L5
│   └── sequencer.py           # 多任务编排（含历史 resume）
├── services/
│   ├── task_persistence.py    # 逐点落库、Task 起止、config 快照
│   └── lab_resume.py          # 任务账本 / 可续测列表 / 收尾
├── instruments/drivers/callbox/mt8821c.py
└── models/__init__.py         # SQLAlchemy：TestRun / TaskRecord / SearchLog / EventLog
```

手机控制：`app/phone/controller.py` → ADB 广播 `com.emc.test.*`。

---

## 5. 关键雷区（踩过的坑）

1. **UE POWER 掉了还在探底**  
   BLER 模式曾用 `BLER < 1` 推断在网，掉链后 BLER 仍可能是 0，一直扫到 -120。  
   **已修**：每点查 `CALLSTATIC?/CALLSTAT?` + `TXPWR?`；低于 `min_tx_power_dbm`（默认 -50）或未 Connected → `link_lost` 立即停。

2. **后端改了 UI 没变**  
   先确认 `/api/health` 的 `build_marker`；杀掉旧 8000 进程再启。前端改了要 `npm run build`（启动脚本在 dist 过期时会 rebuild）。

3. **探底太慢**  
   已做方案 B（有 PASS/FAIL 邻点强制二分）+ 精扫 PASS 不防抖。算法细节可后期再调，**勿优先做花活 UI**。

4. **Desense 为 null**  
   `scenario=idle` 且 `is_reference=true` 的任务不算 Desense；要对场景测点相对 idle 才能出 `desense_db`。

5. **旧 Lab JSON vs DB**  
   崩溃防丢靠 `search_log`，不要再把长测结果只攒在内存/最终 Excel。

---

## 6. 验收与命令

```powershell
cd <repo>\EMCTestTool\platform\backend

# Phase1
.\.venv\Scripts\python.exe ..\..\scripts\accept_phase1_driver_band3.py --profile b3_m_step1 --runs 3

# Phase2
.\.venv\Scripts\python.exe ..\..\scripts\accept_phase2_config_system.py --instrument-id mt8821_lte --band B3

# Phase3 单信道（真机）
.\.venv\Scripts\python.exe ..\..\scripts\accept_phase3_single_channel.py --profile b3_m_step1 --phone-serial <serial>

# Phase4 数据层（无仪表快验）
.\.venv\Scripts\python.exe ..\..\scripts\verify_phase4_data_layer.py
```

### UI 回归（推荐）

1. `/lab` → 填 serial → **单信道自动探底**  
2. 响应记下 `test_run_id` / `task_record_id`  
3. 打开：`/api/lab/tasks/{task_id}/search-log`（点数应增加）  
4. 判读页 `/lab/sensitivity` → **导出 SQLite 探底点 CSV**  
5. （可选）中断后 `/lab` 顶部 **断点续测**，或 `POST /api/lab/runs/{test_run_id}/resume`

### 有用 API

```text
GET  /api/health
GET  /api/lab/tasks/{task_id}/search-log
GET  /api/lab/tasks/{task_id}/events
GET  /api/lab/runs/{test_run_id}/events
GET  /api/lab/runs/{test_run_id}/status
GET  /api/lab/runs/resumable
POST /api/lab/runs/{test_run_id}/resume
GET  /api/export/task/{task_id}/search_log.csv
GET  /api/export/run/{test_run_id}/search_log.csv
```

---

## 7. 建议你继续的开发顺序

1. **断点续测稳定性**（真机中断再续；UI 与状态机收尾）  
2. **Recovery + `event_log` 打全**（ADB/仪表超时可读）  
3. **Band L/M/H → 全 Band**（Task 矩阵，不改探底内核）  
4. **场景系统**（Camera/Music… + Desense L3）  
5. 仪表扩展（CMW500 / MT8000）放后面，接口保持 Task 抽象  

原则：探底算法小改即可；**不要推翻 `TaskRecord` + `search_log` 模型。**

---

## 8. 给接手人的首日检查单

- [ ] Clone / 拿到仓库，启动平台，health 正常  
- [ ] `adb devices` + 仪表连通  
- [ ] 跑通一轮单信道探底，导出 CSV，看到 `linear/binary` 阶段与 `callstatic=6`  
- [ ] 读本文件 + `README.md` + `phase_status.yaml`  
- [ ] 跑 `verify_phase4_data_layer.py` PASS  
- [ ] 与交接人对齐：仪表 IP、线损、手机 serial、下一周只做哪一项  

---

## 9. 联系与补充

- 更细功能说明：`platform/README.md`  
- Phase 关门状态：`platform/config/phase_status.yaml`  
- 历史 Lab 会话样例：`platform/data/lab_sessions/`（体积大，可不拷全量）  
- 本地 DB：`platform/backend/desense_test.db`（含联调数据，交接时可只给空库或自建）

有不清楚的决策以 **本文件 + Phase4「边测边存」方向** 为准；算法参数可后调，**数据不能丢**。
