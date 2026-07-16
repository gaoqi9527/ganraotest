# MT8821C Operation Manual v22 精读笔记（Main / LTE / Maintenance）

> 源文档：`Manual_MT8821C_v22_E.pdf`（M-W3753AE-22.0，约 5134 页合订本）  
> 精读范围：`2_Main_e_22_0`、`8_LTE_e_22_0`、`16_mainte_e_22_0`（仅校准/故障恢复）  
> PDF 页码均为合订本 1-based 页；提炼口径：**手册说法 → 推荐远程命令/状态 → 对我们代码的影响**（`lab.py` / `mt8821c.py` / `sequencer`）  
> **不要改代码**；本文仅作自动化对齐依据。

---

## 0. 关键结论（读本笔记先看这里）

| 主题 | 手册结论 | 自动化推荐 |
|------|----------|------------|
| Start Call | UI「Start Call」= 远程 **`CALLSA`** | `mt8821c.start_call` / lab S10 |
| End Call / Clear | UI「End Call」= 远程 **`CALLSO`**；起小区后用 `CALLPROC ON` + **`CALLSO`** 进入可注册 Idle | `activate_cell`；**切勿**把 `CALLSO` 当成 Start Call |
| 测量触发 | 读完结果再继续：用 **`SWP`**（Single Sync）；`SNGLS` 不等测完；`CONTS` 连续测且不易脚本同步 | **BLER 一律 `SWP`，不用 Continuous** |
| 最小 BLER 序列（已注册后） | 见 §5 | `CALLSA` → 等 Connected → `TESTPRM RX_SENS` → `TPUT_MEAS ON` → `TPUT_SAMPLE n` → `SWP` → `TPUT_BLER?` |
| CALLSTAT | 稳态可读；`CALLSTATIC?` 仅在稳态返回 | 注册成功看 **2**；起呼后测 BLER 看 **6** |

---

## 1. Main Ch5 Display：Status Area / 按钮区

**书签页**：Ch5≈p127；Status Area≈p132；Call processing status≈p146；Start/End Call 按钮≈p245–246；Calibration 按钮≈p264–268。

### 1.1 Status Area（Phone / 测量 / 呼叫）

- **手册说法**：Status Area 可选 Phone1/2、测量软件；可显示 Measurement Status（Measuring… / Stop / End）与 Measurement Error（Level over、Measurement Fail、Time out、Sync loss 等）；Call processing status 显示 Call Status（Idle、Idle(Regist)、Connected 等，随制式变化）与可选 UE Report。远程模式下部分 Alert/Warning（电源/风扇/温度）图标不显示。
- **推荐远程命令/状态**：Phone/制式选择用 STD 类命令（章节内有 Std Selection）；测量状态用 `SWP?`（0=Done / 1=Measuring）或各应用 `MSTAT?`/`RXMSTAT?`；呼叫状态用 **`CALLSTAT?` / `CALLSTATIC?`**（LTE 取值见 §3）。
- **对我们代码的影响**：
  - `mt8821c.py` 已用 `CALLSTAT?` 判定驻网，正确；UI Status 与远程状态含义一致，但自动化应以查询命令为准，不要依赖面板灯文案。
  - `lab.py` 把 CALLSTAT=1 解释为「小区已起未注册」与手册 Idle 相符；继续 BLER 前应收紧到 **2（已注册）再 CALLSA 到 6**，而不是长期允许“1 也继续”。

### 1.2 按钮区：Start Call / End Call

- **手册说法**（Main 5.8.3）：Touch **Start Call** 起呼；前提是双方处于 **idle（等待）**，且 UE 已做位置/号码注册。Touch **End Call** 结束通话并回到 idle；前提是当前处于 **communication（通话中）**。
- **推荐远程命令/状态**：Start Call → **`CALLSA`**；End Call → **`CALLSO`**（LTE Table 6.14-1 明确对应）。刷新呼叫错误码用 `CALLRFR`（非起停呼）。
- **对我们代码的影响**：
  - `mt8821c.py`：`start_call=["CALLSA"]` 正确；`activate_cell=["CALLPROC ON","CALLSO"]` 是「开呼叫处理 + End/Clear 进 Idle/注册态」，**不是 Start Call**——命名与注释必须继续区分（lab 对激活小区描述「非 Start Call」是对的）。
  - 测 BLER 前若仍在 Idle(Regist)=2，必须再 `CALLSA` 到 Connected=6；只注册不起呼可能导致吞吐量/BLER 无效。

### 1.3 校准相关按钮（与 M4/Maint 交叉）

- **手册说法**：`< Calibration` 可做 Band Calibration / Full Calibration，补偿电平频率特性与温漂；换被测件或温度变化后宜 Band Cal；Full Cal 一般给定检，上电后至少暖机约 60 分钟再 Full Cal。校准失败可有 Fail log。
- **推荐远程命令/状态**：`BANDCAL`、`FULLCAL`、`BANDCAL_TEMP <°C>`、**`CALJUDGEHIST?` → PASS/FAIL**（FAIL 会持续到错误日志导出）。
- **对我们代码的影响**：Desense 自动化路径暂无校准命令；若电平不准或 Config Warning/温度超 Band Cal 范围 Warning，应先人工/脚本 `BANDCAL` + `CALJUDGEHIST?`，再跑 `sequencer`，否则 BLER 扫功率会被系统误差污染。

---

## 2. Main Ch7 Remote Control：TCP / 语法 / 同步 / 状态报告

**书签页**：Ch7≈p321；Raw socket≈p329；Syntax≈p332；Status Report≈p337；Synchronization≈p359。

### 2.1 TCP Raw socket

- **手册说法**：接口为 GPIB / **10/100/1000Base-T (Raw socket)** / HiSLIP，三者不可同时用。Raw socket 为 **TCP**；Phone1 端口 **56001**，Phone2 端口 **56002**；需 socket 客户端。进入 Remote 后面板键大多禁用，按 Local/`GTL` 回本地。远程设参直接改值；读结果靠 query。显示单位可能与 remote 响应单位不同。
- **推荐远程命令/状态**：连接目标 IP + `56001`（单 Phone Desense 通常 Phone1）；识别用 `*IDN?`；清事件 `*CLS`；完成查询 `*OPC?`→`1`。
- **对我们代码的影响**：`mt8821c.py` 标注 Raw Socket SCPI 与手册一致；`lab.py` 超时/半开 socket 要按一次命令一等响应建模。勿假设 GPIB SRQ 在 Raw socket 上可用（手册多处写 Raw socket 下部分状态位恒为 0）。

### 2.2 命令语法

- **手册说法**：Command / Query（`?`）/ Response；Header + 空格 + 参数；多参数逗号分隔；分号可连接多条为一条；大小写均可；数值为 NR1/NR2。
- **推荐远程命令/状态**：写：`HEADER arg`；读：`HEADER?`；例：`OLVL -70.0`、`TPUT_SAMPLE 2000`、`TESTPRM RX_SENS`。
- **对我们代码的影响**：现有 profile 字符串模板符合语法；解析 `CALLSTAT?` / `TPUT_BLER?` 时要容忍前缀与空白（驱动里已有正则），因响应单位固定且可能与屏显不同。

### 2.3 测量同步（相对 Continuous / Single）

- **手册说法**（7.7.1）：
  - **`SNGLS`（Single）**：认为“命令已处理完”可立刻收下一命令，**即使测量尚未真正结束**——适合读过程值或“测不完”类业务。
  - **`SWP`（Single Sync）**：启动测量后 **阻塞到本次测量完成** 再接受下一命令——读最终结果时应用 **SWP**，一般不必另写等待逻辑。
  - 另可用 `*OPC?`、轮询 `*STB?`/`*ESR?`/`ESR2?`/`ESR3?`；`*WAI` 因仪表无 overlapped 命令实际意义不大。
- **推荐远程命令/状态**：自动化单次点测 → **`SWP`**；可选再查 `SWP?`（0 Done / 1 Measuring）或 `RXMSTAT?`。避免用 **`CONTS`** 做点 BLER（难界定终点、难与 `TPUT_BLER?` 对齐）。
- **对我们代码的影响**：
  - `bler_measure=["SWP"]` **正确，应保持**。
  - `sequencer` 每功率点应：改 `OLVL` →（可选 settle）→ `SWP` → `TPUT_BLER?`；不要 CONTS。
  - 若将来加 `SNGLS`，必须自建完成同步（如轮询 `SWP?`/`RXMSTAT?`/`*OPC?`），否则会读到未完成快照。

### 2.4 状态报告（精要）

- **手册说法**：IEEE488.2 标准状态模型；与测量结束相关的有 Standard Event（`*ESR?`/`*ESE`/`*OPC`）、Status Byte（`*STB?`/`*SRE`）、以及扩展 END/ERR 事件寄存器（`ESR2?`/`ESE2`、`ESR3?`/`ESE3`）。ERR 含同步丢失等位。Raw socket 下部分服务请求类能力受限。
- **推荐远程命令/状态**：点测 BLER 路径以 **`SWP` 内置等待** 为主，不必先上完整 SRQ 状态机；异常时再查 `*ESR?` / `ESR3?` / `RXMSTAT?`。
- **对我们代码的影响**：当前驱动未深度使用状态寄存器，对单点 `SWP` 足够；卡死或 Sync loss 时 `lab.py` 可增加 `RXMSTAT?`/`MSTAT?` 诊断，不必为了通畅路径强绑 `*SRE`。

---

## 3. Main Ch8 Measurement Commands（触发类）

**书签页**：Ch8≈p361；Measurement Commands≈p366；Calibration Execution≈p367。

### 3.1 SNGLS / SWP / CONTS / MEASSTOP

- **手册说法**（Table 8.6-1）：

| Function | Command | 备注 |
|----------|---------|------|
| Single | `SNGLS`（别名 `S2`） | 非阻塞完成语义 |
| Single (Sync) | **`SWP`**（别名 `TS`） | **等待测完** |
| Continuous | `CONTS`（别名 `S1`） | 连续测量 |
| Current Status | `SWP?` → `0` Done / `1` Measuring | |
| Stop | `MEASSTOP` | |

  测量不能在 common function 屏启动。

- **推荐远程命令/状态**：Desense/BLER **只用 `SWP`**；停测用 `MEASSTOP`；忙闲可 `SWP?`。
- **对我们代码的影响**：与现 profile 一致；`lab.py` S12「SWP + TPUT_BLER?」是手册推荐范式。Continuous 仅作人工演示，不要进 `sequencer`。

### 3.2 校准执行命令（Main 侧）

- **手册说法**：`FULLCAL`、`BANDCAL`、`BANDCAL_TEMP`、`CALJUDGEHIST?`（PASS/FAIL）。
- **推荐远程命令/状态**：见 §1.3 / §6。
- **对我们代码的影响**：可作为实验室开机自检脚本，独立于 Desense run。

---

## 4. LTE Ch3 Call Processing：Start/End、状态机

**书签页**：Ch3≈p2685；3.6 Call Processing≈p2720；远程摘要 Table 6.14≈p2996。

### 4.1 CALLPROC / CALLSA / CALLSO

- **手册说法**：
  - **`CALLPROC`**：Common Parameters，开/关呼叫处理（ON/OFF/ARB）。ON 才进入真正呼叫连接模式。
  - **`CALLSA`**：**Start CALL** — 启动呼叫处理；Continuous 测量中若 Measurement Item=Normal，Start/End Call 会终止测量。
  - **`CALLSO`**：**End CALL** — 结束呼叫处理。
  - UI 流程：须先 idle 且完成 **location registration**，再 Start Call；End Call 须在通信态。
- **推荐远程命令/状态**：
  1. `CALLPROC ON`
  2. `CALLSO`（清理/落到可注册 Idle，对应 lab「位置注册，非 Start Call」）
  3. 等 `CALLSTAT?`→**2** Idle(Regist)
  4. `CALLSA` → 等 **6** Connected
  5. 结束会话：`CALLSO` → 回到 Idle/Idle(Regist)
- **对我们代码的影响**：
  - **明确区分：Start Call=`CALLSA`；End Call/Clear=`CALLSO`。**
  - `activate_cell` 用 `CALLSO` 正确；`start_call` 用 `CALLSA` 正确。
  - `connected_tokens`/`callstat_registered_codes` 现含 2 与 6：可编程上把 **“已注册可起呼”=2** 与 **“已连接可测 TPUT/BLER”=6** 分开，避免在 2 上直接扫 BLER。

### 4.2 CALLSTAT / CALLSTATIC 含义表（手册原文归纳）

**`CALLSTAT?`**（查询瞬间状态，LTE 3.6）：

| seq_code | Status | 含义（手册） |
|---------:|--------|--------------|
| 0 | Off | 呼叫处理功能 Off |
| 1 | Idle | 空闲 |
| 2 | Idle (Regist) | 完成注册后的空闲 |
| 3 | Registration | 正在位置注册 |
| 4 | UE Origination | UE 侧发起连接 |
| 5 | NW Origination | 仪表侧发起连接 |
| 6 | Connected | 传输/通话中 |
| 13 | Handover | 切换中 |
| 14 | NW Release | 仪表侧释放 |
| 15 | UE Release | UE 侧释放 |
| 16 | Detach | Detach 中 |
| 17 | Setup | 状态迁移 Setup |

**`CALLSTATIC?`**（仅当状态为静态 Off / Idle / Idle(Regist) / Connected 才返回；仅远程）：

| seq_code | Status |
|---------:|--------|
| 0 | Off |
| 1 | Idle |
| 2 | Idle (Regist) |
| 6 | Connected |

- **对我们代码的影响**：轮询注册更适合 `CALLSTATIC?`（避免读到 3/4/5/17 过渡态误判）；`lab.py` 等待注册可用 `CALLSTATIC?==2`；起呼完成用 `CALLSTATIC?==6` 或 `CALLSTAT?==6`。代码注释「实验室实测驻网成功=6」若指 UI 已 Connected，与起呼后一致；若从未 CALLSA 却见 6，需用实物再核对——手册定义 **2=已注册 Idle，6=Connected**。

---

## 5. LTE Ch4 / Ch6：RX Sensitivity、Throughput、BLER 与远程命令

**书签页**：Fundamental Measurements≈p2727；Starting Measurement≈p2729；Throughput UI≈p2806；`TPUT_BLER?` 说明≈p2814；Remote Ch6≈p2895；Call cmds≈p2996；Throughput cmds≈p3040。  
参数：`TPUT_SAMPLE`≈p2579；`TPUT_MEAS`≈p2590；`TESTPRM`/`RX_SENS`≈p2610–2611（属 LTE Parameters，但开通 RX Sens 模板所必需）。

### 5.1 测量启动与状态（UI / 查询）

- **手册说法**：先设齐参数并确认 UE/仪表就绪后再测。Measurement Indicator：Measuring / Stop / End / End Pass / End Fail；错误含 Level over、Reference Signal not found、Measurement Failed、Time out、Sync loss 等。`SWPANDPG`= Single 测量后再 Start Call（PRACH 等 Idle 场景），**不是**常规 BLER 路径。
- **推荐远程命令/状态**：通用触发仍用 Main 的 **`SWP`**；状态 `MSTAT?` / `TXMSTAT?` / `RXMSTAT?`（RX：0 正常结束，6 同步建立中，7 同步丢失，9 未测，13 接收超时等）。
- **对我们代码的影响**：`sequencer` 扫功率遇全程 ~100% BLER 时，应对照 Sync loss / Level / 是否 Connected=6，而非只重试 SWP。

### 5.2 Throughput / BLER 含义

- **手册说法**：Throughput 结果含 kbps、相对 Max 的 %、Code Word、**Transmitted/Sample**（Sample 由 Number of Sample 设定）。**`TPUT_BLER?`** 为 DL Block Error Rate，默认 **Error/Transmitted** 实数，分辨率 0.0001；可选 `EXP`、以及 PCC/SCCn。还有 `TPUT_BLERCNT?`、`TPUT_BLERTRANSMIT?` 等计数查询。`TPUT? PER`（驱动备用路径）属吞吐量百分比类查询，语义 **不是** 与 `TPUT_BLER?` 同一量。
- **推荐远程命令/状态**：真 BLER → **`TPUT_BLER?`**；样本数 → **`TPUT_SAMPLE`**（范围 1…99999999，初值 2000）；开关项 → **`TPUT_MEAS ON`**（仅 Measurement Item=Normal）；灵敏度模板 → **`TESTPRM RX_SENS`**（Test No.55，RX – Reference Sens./Freq. Error，对应 3GPP 7.3 Reference sensitivity level）。可选 `TPUT_EARLY ON` 提前结束（3GPP TS36.521-1 G.2），Desense 默认路径可不依赖 Early。
- **对我们代码的影响**：
  - `bler_prepare` 三件套与手册一致，应保持。
  - 默认 `bler_query=TPUT_BLER?` 正确；`TPUT? PER` 仅备用，换算式要与真 BLER 区分（驱动注释已说明）。
  - `sequencer` 的 `measurements_per_step` 应映射为 `TPUT_SAMPLE`，样本太小会噪声大，太大则每点/每频点时间膨胀。

### 5.3 最小 BLER 测量命令序列（注册完成后）

假定：LTE 软件已选、频点/`OLVL`/路损等已设，且 **`CALLSTAT?`/`CALLSTATIC?` = 2（Idle Regist）**。

```text
CALLSA
; 轮询至 CALLSTATIC? == 6（Connected）；超时则失败退出
TESTPRM RX_SENS
TPUT_MEAS ON
TPUT_SAMPLE <N>          ; 例如 2000 或与 measurements_per_step 一致
SWP                      ; 同步单次；不要用 CONTS / 不要只用 SNGLS
TPUT_BLER?               ; 读 Error/Transmitted，约 0~1
```

多功率点（灵敏度扫描）在环内重复：

```text
OLVL <power_dbm>
; 可选短 settle
SWP
TPUT_BLER?
```

结束或清呼叫：

```text
CALLSO                   ; End Call，回到 Idle/Idle(Regist)
```

- **对我们代码的影响**：对齐 lab **S10（CALLSA）→ S11（TESTPRM/TPUT_*）→ S12（SWP+TPUT_BLER?）→ S13（改 OLVL 扫）**；`sequencer` 正式灵敏度路径应走同一命令链，避免用 CALLSTAT 代理 BLER 的遗留模式。

### 5.4 LTE 远程命令表（与自动化直接相关）

**Call Processing（Table 6.14-1）**：`CALLSA`、`CALLSO`、`CALLRFR`、`CALLSTAT?`、`CALLSTATIC?`、…

**Measurement（Table 6.15-1）**：`SWPANDPG`、`MSTAT?`、`TXMSTAT?`、`RXMSTAT?`、`TOTALPASS?` —— 常规 BLER 启动仍用 Main **`SWP`**。

**Throughput Measurement（6.22，结果查询）**：`TPUT_BLER?`、`TPUT_CW0?`/`PER`、`TPUT_BLERCNT*`、`UL_TPUT_BLER?` 等。

---

## 6. Maintenance Ch13（仅校准 / 异常恢复）— M4 摘要

**书签页**：Part `16_mainte_e_22_0`≈p4519；Ch13≈p5061；Calibration≈p5062；Cleaning≈p5065；Software Recovery Win7≈p5069 / Win10≈p5098；Troubleshooting≈p5112。  
（**不**精读 Performance Test 全章。）

### 6.1 Calibration（定标与失败）

- **手册说法**：建议每年 1–2 次外校参考振荡器；不满足规格则联系 Anritsu。参考晶振老化约 ≤2×10⁻⁸/day；Freq Adjust 背面微调，目标 1000 MHz ±10 Hz（配合计数器）。与 Main 侧 **Band/Full Calibration**（内部电平校准）不同：Maint 13.1 偏 **参考频率外校**；日常自动化更常遇到的是 Band/Full Cal 失败与温度 Warning。
- **推荐远程命令/状态**（内部校准，见 Main）：测前 `BANDCAL`（换机/温变）；定检 `FULLCAL`（先暖机 ≥60 min）；`CALJUDGEHIST?`→**FAIL** 则导出 Fail log，**在 FAIL 清除前持续返回 FAIL**。
- **对我们代码的影响**：平台可不自动跑 FULLCAL；实验室 checklist：上电暖机 → Band Cal → `CALJUDGEHIST?`=PASS → 再开 lab/sequencer。校准 FAIL 时不应解读为手机灵敏度差。

### 6.2 Cleaning / 存放（简）

- **手册说法**：断电拔电源后干软布清洁；重污用稀释中性洗涤剂；**禁用**苯、稀料、酒精类溶剂。
- **推荐远程命令/状态**：无。
- **对我们代码的影响**：无；属现场维护。

### 6.3 Software Recovery（异常系统恢复）

- **手册说法**：用机内 SSD 恢复映像；**会清空** Win7 下 C 盘数据 / Win10 下 C+D 数据，务必外置备份。需 USB 键鼠。Win10：开机高级选项 → Troubleshoot → Advanced options → 恢复流程。恢复后 **应用软件未装**，需重装测量软件与安全更新。
- **推荐远程命令/状态**：无 SCPI；属 OS 灾难恢复。
- **对我们代码的影响**：远程自动化无力修复 OS；仪表变砖/系统损坏时中止 run，走现场恢复，不在 `sequencer` 内重试 SCPI。

### 6.4 Troubleshooting（与自动化相关条目）

- **手册说法（节选）**：
  - 无法接通呼叫：检查 RF Output 连接器、参数、手机是否就绪。
  - 面板键无响应：处于 Remote —— 按 Local。
  - Call has dropped：解调/信号状态异常，查参数与测量信号。
  - 无法进 Remote：GPIB/LAN 线与地址。
  - 显示值 ≠ 响应值：remote **响应单位**与屏显不同。
  - Undefined command / Invalid numeric|string|unit：命令头拼写、参数类型、单位错误。
- **推荐远程命令/状态**：连接/命令错误时先 `*IDN?`；呼叫失败查 `CALLSTAT?` + RF/`OLVL`；单位争议以 remote 响应为准解析 BLER。
- **对我们代码的影响**：`lab.py` 报错信息可映射上述类别（未定义命令、通话掉线、Remote 占线）；`mt8821c.py` 解析 BLER 必须以查询回值为准。

---

## 7. 与现有代码的对照清单

| 现有实现 | 手册符合度 | 建议（笔记级，不改代码） |
|----------|------------|--------------------------|
| `activate_cell`: `CALLPROC ON` + `CALLSO` | 符合「开呼叫处理 + End/Clear」 | 注释继续强调 ≠ Start Call |
| `start_call`: `CALLSA` | 符合 Start Call | 起呼后闸门用状态 **6** |
| `CALLSTAT?` 接受 2 与 6 | 2=已注册，6=Connected | 拆成两阶段闸门更贴手册 |
| `TESTPRM RX_SENS` + `TPUT_MEAS ON` + `TPUT_SAMPLE` + `SWP` + `TPUT_BLER?` | 符合最小 BLER 链 | 保持；禁用 CONTS |
| lab S10–S13 编排 | 与手册自动化路径一致 | S13 每点 `OLVL`→`SWP`→`TPUT_BLER?` |
| `sequencer` 调灵敏度 | 依赖驱动 bler 路径 | 正式路径勿退回 CALLSTAT 代理 BLER |
| 校准 | 未接入 | M4：人工/脚本 Band Cal + `CALJUDGEHIST?` |

---

## 8. 页码速查（合订本 PDF）

| 内容 | 约页 |
|------|------|
| Main Status Area | 132–146 |
| Main Start/End Call 按钮 | 245–246 |
| Main Calibration 按钮 / 错误 | 264–268 |
| Main Remote / Raw socket | 321–331 |
| Main Command Syntax | 332– |
| Main Sync（SWP vs SNGLS） | 359–360 |
| Main Measurement Commands | 366–367 |
| LTE Call Processing 3.6 | 2720–2721 |
| LTE Starting Measurement | 2729–2733 |
| LTE Throughput / TPUT_BLER? | 2806–2817 |
| LTE TESTPRM RX_SENS | 2610–2611 |
| LTE TPUT_SAMPLE / TPUT_MEAS | 2579 / 2590 |
| LTE Remote Call / Meas / Tput tables | 2996–2997 / 3040+ |
| Maintenance Ch13 | 5061–5114+ |

---

*提取工具：pypdf。命令名与状态码以手册英文原文为准；中文为对照说明。*
