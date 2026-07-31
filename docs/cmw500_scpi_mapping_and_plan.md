# CMW500 指令对照表与实施清单

> 目标：在**不重写** lab / 矩阵 / SearchEngine 的前提下，用 R&S CMW500 替换/并行 Anritsu MT8821。  
> 通信：继续 **TCP/IP 网线**（CMW 默认远程端口多为 **5025**，以台面为准）。  
> 状态：本文中的 CMW 命令为 **R&S SIGN/WLAN 常见写法 + 平台能力映射**；台面联调前须用本机手册核对，标为「待确认」的项不得直接当最终量产指令。

---

## 0. 原则与范围

| 原则 | 说明 |
|------|------|
| Profile 驱动 | 新建 `cmw500_lte` / `cmw500_wcdma` / `cmw500_gsm` / `cmw500_wifi`，填满与 MT8821 相同的 `scpi_profile` 键 |
| 方法面不变 | Lab/matrix 只调 `BaseCallBox` + MT8821 已暴露的扩展方法（`apply_full_setup`、`start_call`、`prepare_bler_measurement`、`measure_sensitivity` 等） |
| LTE 先行 | 先打通 LTE Desense 矩阵，再 WCDMA → GSM；WiFi 单独产品线，不阻塞蜂窝 |
| 状态码本地化 | CMW 的 `FETCh:*:SIGN:STATe?` 返回字符串（如 `OFF/ON/ATT`），需在驱动里映射到平台 `callstat_*` 语义 |

现有仓库：

| 项 | 路径 |
|----|------|
| MT8821 生产 profile | `platform/config/instruments.yaml` → `mt8821_lte/wcdma/gsm` |
| CMW 骨架驱动 | `platform/backend/app/instruments/drivers/callbox/cmw500.py`（约 113 行） |
| 空壳条目 | `cmw500_wifi` / `cmw500_sim` / `mt8000_nr`（`instrument_type: cmw500`，无 `scpi_profile`） |

---

## 1. 平台 profile 键 → 能力（四制式共用骨架）

下表列出 **Lab/Desense 真正会用到的键**。CMW 每个 cellular profile 至少覆盖「必需」列。

| profile 键 | 平台用途 | LTE | WCDMA | GSM | WiFi |
|------------|----------|-----|-------|-----|------|
| `preset` | 复位 | 必需 | 必需 | 必需 | 可选 |
| `select_*` / `select_rat` | 开对应 SIGN/WLAN 模块 | 必需 | 必需 | 必需 | 必需 |
| `set_sim_model` | 测试 SIM / 鉴权相关 | 必需 | 必需 | 视固件 | N/A |
| `set_ext_loss` | UL/DL 线损 | 必需 | 必需 | 必需 | 必需（路径损耗） |
| `set_band` | Band + DL/UL 信道 | 必需 | 必需 | 必需 | 信道/频点 |
| `set_bandwidth` | LTE 带宽 | 必需 | N/A | N/A | 带宽/标准 |
| `set_cell_power` | 注册功率 / 场景恢复 | 必需 | 必需 | 必需 | AP 功率 |
| `set_cell_power_sweep` | 扫功率仅改 DL | 必需 | 必需 | 必需 | 扫功率 |
| `activate_cell` / `stop_cell` | 小区开/关 | 必需 | 必需 | 必需 | SoftAP 开/关 |
| `start_call` / `end_call` | 起呼/挂断 | 必需 | 必需 | 必需 | 关联/去关联 |
| `enter_loopback` | WCDMA Test Loop / GSM Loopback | N/A | 必需 | 必需 | N/A |
| `connection_state_query` | 驻网/接通轮询 | 必需 | 必需 | 必需 | 关联状态 |
| `bler_prepare` | 测量准备 | 必需 | 必需 | 必需 | PER 准备 |
| `bler_start_continuous` | GSM 接通后 Continuous | — | 可选 | 必需 | — |
| `bler_measure` | LTE 触发（MT8821=`SWP`） | 按仪表 | 常为空 | 常为空 | 触发 |
| `bler_query` | 读 BLER/BER/PER | 必需 | 必需 | 必需 | 必需 |
| `gsm_ber_window_*` | GSM 三窗采样 | — | — | 建议保留语义 | — |
| `rsrp_query` / `tx_power_query` | 门禁（可先 skip） | 可选 | 可选 | 常 skip | RSS/RSSI |
| 标量：`sensitivity_mode` 等 | SearchEngine 行为 | `bler` | `ber` | `ber` | `per`/`bler` |
| `callstat_*` | 驻网/接通码 | **字符串→码映射** | 同左 | 同左 | 同左 |

---

## 2. LTE 指令对照（`cmw500_lte`）

### 2.1 配置 / 小区 / 呼叫

| 平台键 / 步骤 | MT8821（现行） | CMW500 建议等价（待手册确认） | 备注 |
|---------------|----------------|-------------------------------|------|
| `preset` | `PRESET` | `*RST` 或 `SYSTem:PRESet` | 确认是否清 SIGN 配置 |
| `select_lte` | `STDSEL LTE` | `SOURce:LTE:SIGN:STATe ON` / 关其它 RAT | 现驱动写 `CONFigure:LTE:SIGN:STATe ON`——需核对正确子系统（SOUR vs CONF） |
| `set_sim_model` | `SIMMODELNUM {sim}` | `CONFigure:LTE:SIGN:CELL:SECurity:…` / 内置测试 SIM 相关 | 与白卡/鉴权策略绑定 |
| `set_ext_loss` | `EXTLOSSW` + `ULEXTLOSS`/`DLEXTLOSS` | `CONFigure:LTE:SIGN:RFSettings:EATTenuation:…` 或外部衰减表 | UL/DL 分开 |
| `set_band` | `BAND` + `DLCHAN`/`ULCHAN` | `CONFigure:LTE:SIGN:BAND` + `…:CHANnel:DL/UL` | 现驱动仅写了 CHANnel |
| `set_bandwidth` | `BANDWIDTH {label}` | `CONFigure:LTE:SIGN:CELL:BANDwidth:DL` | 平台用 MHz→仪表枚举 |
| `set_cell_power` | `OLVL {p}` | `CONFigure:LTE:SIGN:DL:RSEPre:LEVel {p}` 或 `…:POWer` | **与现驱动 `DL:POWer` 核对手册主功率参数名** |
| `activate_cell` | `CALLPROC ON` + `CALLSO` | `CALL:LTE:SIGN:CELL:ACTion ON` / `…:PSWitched:ACTion CONN` | 先开小区再等 ATT |
| `stop_cell` | `CALLPROC OFF` | `CALL:LTE:SIGN:CELL:ACTion OFF` | |
| `start_call` | `CALLSA` | `CALL:LTE:SIGN:PSWitched:ACTion CONN` 或 `…:CSWitched` | Desense 多为 PS 数据；确认 RX sensitivity 场景 |
| `end_call` | `CALLSO` | `CALL:LTE:SIGN:PSWitched:ACTion DISC` | |
| `connection_state_query` | `CALLSTAT?` | `FETCh:LTE:SIGN:PSWitched:STATe?` / `FETCh:LTE:SIGN:STATe?` | 现驱动用 `FETCh:LTE:SIGN:STATe?`，期望含 `ATT` |
| 驻网语义 | 码 2/6 | `OFF`/`ON`/`ATT`/`CONN`… → 映射 `callstat_registered_codes` / `connected` | **必须做状态机适配层** |

### 2.2 BLER / 灵敏度

| 平台键 / 步骤 | MT8821（现行） | CMW500 建议等价（待确认） | 备注 |
|---------------|----------------|---------------------------|------|
| `bler_prepare` | `TESTPRM RX_SENS` + `TPUT_MEAS ON` + `TPUT_SAMPLE n` | `CONFigure:LTE:SIGN:EBLer:…` / `…:REPetition` / 采样帧数 | 对齐平台 `measurements_per_step` |
| `bler_measure` | `SWP` | 常为空或 `INITiate:LTE:SIGN:EBLer` | CMW 多为 Continuous/单次 INIT |
| `bler_query` | `TPUT_BLER?` | `FETCh:LTE:SIGN:EBLer:RELiability?` + `…:PERCent?` / `…:BLER?` | 现驱动 `FETCh:LTE:SIGN:BLER? n` **很可能不是最终语法** |
| `rsrp_query` | `RSRP?` | `FETCh:LTE:SIGN:UEReport:RSRP?` 等 | 可先 `skip_rsrp_query: true` |
| `tx_power_query` | `TXPWR?` | `FETCh:LTE:SIGN:UESinfo:TXPower?` 等 | 可先 skip |
| `sensitivity_mode` | `bler` | `bler` | 复用 SearchEngine |

### 2.3 LTE 实施验收点

1. `*IDN?` 通，端口 5025。  
2. 开 LTE SIGN → 设 Band/信道/带宽/线损/功率 → UE 附着（ATT）。  
3. 进入可测态 → BLER 读数稳定。  
4. 矩阵 `screen_off` 单信道探底曲线与 MT8821 同机对比（允许系统差，趋势一致）。  

---

## 3. WCDMA 指令对照（`cmw500_wcdma`）

| 平台键 / 步骤 | MT8821（现行） | CMW500 建议等价（待确认） | 备注 |
|---------------|----------------|---------------------------|------|
| `select_wcdma` | `STDSEL WCDMA` | `SOURce:WCDMa:SIGN:STATe ON`（关 LTE/GSM） | 固件需 WCDMA SIGN 选件 |
| `set_sim_model` | `SIMMODELNUM` + `INTEGRITY ON` | CMW 安全/完整性相关 CONF | |
| `set_ext_loss` | `DLEXTLOSSW`/`ULEXTLOSSW` + loss | `CONFigure:WCDMa:SIGN:RFSettings:EATT…` | |
| `set_band` | `BANDIND` + `DLCHAN`/`ULCHAN` | `CONFigure:WCDMa:SIGN:CARRier:BAND` + `…:CHANnel:UL/DL` | 平台已有 B1 Mid 等 |
| `set_cell_power` | `OLVL` + `ILVL` | `CONFigure:WCDMa:SIGN:DL:LEVel` / `…:UL:UEPClass` | ILVL 语义需对照 |
| `set_ber_limit` | `BER_LIMIT {pct}` | `CONFigure:WCDMa:SIGN:BER:LIMit` 或判据在平台侧 | 平台目标 BER=0.001 → 0.1% |
| `activate_cell` | `CALLPROC ON`+`CALLSO` | `CALL:WCDMa:SIGN:CELL:ACTion ON` | |
| `start_call` | `CALLSA` | `CALL:WCDMa:SIGN:CSWitched:ACTion CONN` | |
| `enter_loopback` | `TESTMODE MODE1/2` | `CONFigure:WCDMa:SIGN:UL:TCHannels:TYPE RMC` + Loop 模式相关 | **对标 Loop Mode 1/2** |
| `connection_state` | `CALLSTAT?`（7–12=Loop） | `FETCh:WCDMa:SIGN:CSWitched:STATe?` | 映射到 `callstat_connected_codes` |
| `bler_prepare` | `BER_LIMIT`+`BER_SAMPLE`+`BER_MEASINPUT RF`+`CONTS`+`BER_MEAS ON` | `CONFigure:WCDMa:SIGN:BER:…` + `INITiate`/`CONTinuous` | Continuous 语义对齐 |
| `bler_query` | `BER?` | `FETCh:WCDMa:SIGN:BER:RATio?` / `…:PERCent?` | 确认单位 % vs 比率 |
| `bler_measure` | `[]` | `[]` 或 INIT | 与 MT8821 一样改功率后直接读 |

### WCDMA 实施验收点

1. Idle 注册 → 进入 Loop Mode（非语音）。  
2. Continuous BER 在固定 OLVL 下可读。  
3. 矩阵 top3（L/M/H）+ 灭屏基准。  

---

## 4. GSM 指令对照（`cmw500_gsm`）

| 平台键 / 步骤 | MT8821（现行） | CMW500 建议等价（待确认） | 备注 |
|---------------|----------------|---------------------------|------|
| `select_gsm` | `STDSEL GSM` | `SOURce:GSM:SIGN:STATe ON` | 需 GSM/GPRS SIGN 选件 |
| `set_ext_loss` | `EXTLOSSW` + `DLEXTLOSS BANDx`… | CMW GSM RF EATT / External Attenuation | |
| `set_band` | `OPEMODE/SYSCMB/CTRLBAND/CHAN`… | `CONFigure:GSM:SIGN:BAND` + `…:CHANnel` | ARFCN 映射保持平台 `band_index` |
| `set_cell_power` | `OLVL`+`MSPWR`+`ILVL`+PCL | `CONFigure:GSM:SIGN:RFSettings:LEVel:TCH` + MS 功率等级 | **通话中只改 DL Level（对齐 `for_sweep`）** |
| `set_lac` | `LAC {lac}` | `CONFigure:GSM:SIGN:CELL:ID…` / LAC | |
| `activate_cell` | `CALLPROC ON`+`CALLSO` | `CALL:GSM:SIGN:CELL:ACTion ON` | |
| `start_call` | `CALLSA` | `CALL:GSM:SIGN:CSWitched:ACTion CONN` / 寻呼 | 平台仍 ADB 接听 |
| `enter_loopback` | `LOOPBACK ON` | `CONFigure:GSM:SIGN:BER:LOOP` / TCH Loop | Idle 设置，接通后勿重复 |
| `connection_state` | `CALLSTAT?`（7=Communication） | `FETCh:GSM:SIGN:CSWitched:STATe?` | Idle vs Connected 映射 |
| `bler_prepare` | RF + `LBTYPE FAST` + `BER_SAMPLE FAST,n` + `BER_MEAS ON` | `CONFigure:GSM:SIGN:BER:…` Fast BER | |
| `bler_start_continuous` | `CONTS` | Continuous 模式命令 | **须接通且稳定后** |
| `bler_query` | `BER? FAST` | `FETCh:GSM:SIGN:BER:RATio?` | 百分比解析复用 |
| `ber_progress_query` | `BERRECEIVE? FAST` | 有则映射；无则改时间窗/样本完成查询 | **若无进度查询，保留三窗语义用定时+读 BER** |
| `ber_error_count_query` | `BERCNT? FAST` | 对应 Error Count 查询 | 可降级仅用 BER |
| `gsm_ber_window_start` | `BER_MEAS OFF/ON` | 复位测量开关 | |

### GSM 实施验收点

1. 复用现网 G0–G14 语义：Idle 准备 → 寻呼接听 → 稳定 Communication → Continuous → 三窗 BER。  
2. 同信道场景 OLVL 回退 +10 dB 逻辑不改。  
3. 亮屏解锁/最大亮度等手机侧保持不变。  

---

## 5. WiFi 指令对照（`cmw500_wifi`）

> 平台蜂窝矩阵 **尚未** 以 WiFi 为生产路径；WiFi 是独立能力。对照表按「未来 Desense/PER 扫功率」预留。

| 平台能力 | MT8821 | CMW500 WLAN（待确认） | 备注 |
|----------|--------|----------------------|------|
| 传输 | — | TCP 5025 | 与蜂窝同一台 CMW 时注意模块互斥 |
| 开 WLAN | — | `SOURce:WLAN:SIGN:STATe ON` 或 `…:EVALuator` | SoftAP vs 仪表分析仪模式二选一 |
| 标准/带宽 | — | `CONFigure:WLAN:SIGN:STANdard` / `CHANnel` / `BANDwidth` | 802.11a/b/g/n/ac… |
| 功率 | — | `CONFigure:WLAN:SIGN:RFSettings:LEVel` | |
| 线损 | — | External Attenuation | |
| 关联状态 | — | `FETCh:WLAN:SIGN:STATe?` / Association | |
| 误包率 | — | `FETCh:WLAN:SIGN:PER?` / `…:PERCent` | `sensitivity_mode: per` 或映射到 bler 字段 |
| 扫功率 | — | 改 Level + 读 PER | 可复用 SearchEngine（把 PER 当 bler） |

### WiFi 实施验收点

1. SoftAP 可关联 → 固定功率 PER 可读。  
2. UI 制式 WiFi 可选且绑定 `cmw500_wifi`。  
3. 不阻塞 LTE/WCDMA/GSM 交付。  

---

## 6. 驱动与配置落地结构（建议）

```
platform/config/instruments.yaml
  cmw500_lte:     instrument_type: cmw500 + scpi_profile（完整）
  cmw500_wcdma:   同上
  cmw500_gsm:     同上
  cmw500_wifi:    同上（可先半套）

platform/backend/app/instruments/drivers/callbox/cmw500.py
  - 复用「profile 渲染 + write/write」模式（可抽公共 mixin，或先从 mt8821c 拷贝精简）
  - 增加 _map_sign_state()：字符串状态 → 注册/接通
  - 实现：apply_full_setup, start/end_call, prepare_bler, measure_sensitivity(走 SearchEngine)
  - LTE 先删掉硬编码的简化 sweep，改为与 MT8821 同构
```

**不要**把 Anritsu 命令写进 `lab.py` 步骤描述以外的执行路径；执行只调驱动方法。

---

## 7. UI 增加项（与对照表配套）

| 项 | 说明 | 优先级 |
|----|------|--------|
| 厂商选择 | `Anritsu MT8821` / `R&S CMW500`（localStorage） | P0 |
| 仪表过滤 | 按 `instrument_type`：`mt8821c` vs `cmw500` | P0 |
| 制式→profile | LTE→`cmw500_lte` 等自动切换 | P0 |
| 默认连接页 | LabWorkbench / 仪表状态默认跟厂商 | P1 |
| 分步文案 | S/W/G 步骤标题中性化或按厂商切换 | P1 |
| WiFi 入口 | 测试技术 WiFi 解禁 + 参数区 | P2 |
| 连接提示 | CMW 默认端口 5025、模块选件提示 | P1 |

---

## 8. 实施清单（按阶段打勾）

### Phase 0 — 台面与手册（0.5–1 天）

- [ ] 确认 CMW 选件：LTE SIGN / WCDMA SIGN / GSM SIGN / WLAN  
- [ ] 确认远程控制：IP、端口（5025？）、terminator、超时  
- [ ] 拿到本机 Remote Control 手册 PDF，替换本文「待确认」命令  
- [ ] `*IDN?` / 开 LTE SIGN / 查 STATe 冒烟  

### Phase 1 — 驱动骨架（1–2 天）

- [ ] `CMW500` 改为 profile 驱动（对齐 MT8821 的 `_render_commands` / `_try_write_many`）  
- [ ] 状态查询映射层（ATT/CONN ↔ registered/connected）  
- [ ] 新增 `cmw500_lte` yaml（先填已确认命令，未确认处留注释）  
- [ ] 修正 `mt8000_nr` 误用 `instrument_type: cmw500`（可选独立类型）  

### Phase 2 — LTE 打通（3–5 天）

- [ ] `apply_full_setup`：preset / band / BW / loss / power / cell on  
- [ ] 驻网等待 + start/end call  
- [ ] `prepare_bler_measurement` + `read_bler` / `measure_sensitivity`（SearchEngine）  
- [ ] Lab 分步 LTE 全流程  
- [ ] 矩阵：单 Band × top3 × screen_off/on 冒烟  
- [ ] UI：厂商切换 + profile 自动选择  

### Phase 3 — WCDMA（3–5 天）

- [ ] `cmw500_wcdma` profile  
- [ ] Test Loop / BER Continuous  
- [ ] 矩阵 top3 + 场景复用通话  
- [ ] 与 MT8821 WCDMA 结果抽检对比  

### Phase 4 — GSM（4–7 天）

- [ ] `cmw500_gsm` profile  
- [ ] Idle Loopback + 接听稳定门控 + Continuous  
- [ ] BER 窗策略（有进度查询用窗；无则定时三读聚合）  
- [ ] 矩阵四频 + 场景；OLVL +10 dB 复用验证  

### Phase 5 — WiFi（并行/后置）

- [ ] `cmw500_wifi` SoftAP + PER  
- [ ] UI WiFi 参数与导出  
- [ ] 与蜂窝模块互斥策略（同机切换顺序）  

### Phase 6 — 收尾

- [ ] `cmw500_sim` 模拟器补齐关键查询（CI）  
- [ ] 文档：把本文「待确认」更新为「台面已验证」并注明固件版本  
- [ ] 里程碑提交 / 可选再打 exe  

---

## 9. 风险与依赖

| 风险 | 缓解 |
|------|------|
| 手册命令与固件不一致 | Phase 0 强制台面 `*IDN?` + 单命令验证再写 yaml |
| CMW 状态为字符串、平台按 int callstat | 驱动内映射表，profile 仍可配「虚拟码」 |
| GSM 无 BERRECEIVE 等价 | 降级为固定时长三窗读 `BER?` |
| 同机多 RAT 互斥 | `select_rat` 显式关其它 SIGN |
| WiFi 与蜂窝抢资源 | UI 提示；切换厂商/制式时强制 stop_cell |
| 现 `cmw500.py` 简化 sweep 与 SearchEngine 行为不一致 | Phase 1 起废弃硬编码 sweep |

---

## 10. 建议的下一步（立即）

1. 你提供 CMW **固件选件列表** + Remote Control 手册版本（或 PDF 路径）。  
2. 我按手册把本文 LTE 表「待确认」改成**可直接粘贴进 `instruments.yaml` 的命令**。  
3. 开工 Phase 1–2（`cmw500_lte` + 厂商 UI），先交付可矩阵跑的 LTE。

---

*文档版本：2026-07-28 · 基于当前 `mt8821_*` profile 与 `cmw500.py` 骨架整理*
