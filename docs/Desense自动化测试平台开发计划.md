# Desense自动化测试平台开发计划（可编辑）

> 版本：v1  
> 更新时间：2026-07-08  
> 适用范围：EMCTestTool + MT8821C + 手机ADB/EMC APK

---

## 1. 项目目标

- 构建可复用的 Desense 自动化测试平台，输出以下核心结果：
  - `sensitivity_dbm`（5% BLER灵敏度）
  - `desense_db`（场景相对基准灵敏度差值）
- 首版（P0）聚焦：
  - `LTE B3`
  - 单信道（DL 1575 / UL 19575）
  - 场景：`reference`、`lcd_on`

---

## 2. 里程碑与阶段计划

### M1：单点BLER闭环（P0）

**目标**：验证“可稳定读取真实BLER”。

**任务清单**
- [ ] 仪表配置下发（Preset/Band/Channel/BW/Power）
- [ ] 注网状态确认（CALLSTAT可用）
- [ ] Start Call（CALLSA）
- [ ] BLER准备（TESTPRM RX_SENS + TPUT_MEAS ON + TPUT_SAMPLE）
- [ ] 单点测量（SWP + TPUT_BLER?）
- [ ] 日志展示原始SCPI与解析值

**验收标准**
- 连续3次测量均返回有效BLER
- 无fallback、无假通过

---

### M2：灵敏度扫功率（P0）

**目标**：输出可复测的 `sensitivity_dbm`。

**任务清单**
- [ ] 增加 OLVL 扫描循环（start/stop/step可配置）
- [ ] 每步执行 SWP + TPUT_BLER?
- [ ] 实现5% BLER插值计算
- [ ] 返回 `sweep_data`、`sensitivity_dbm`

**验收标准**
- 输出完整扫功率曲线
- 灵敏度结果可重复（同条件重复测试偏差可接受）

---

### M3：Desense场景对比（P0）

**目标**：输出 `desense_db`。

**任务清单**
- [ ] 场景编排（reference -> lcd_on）
- [ ] 每个场景执行完整扫功率
- [ ] 计算 desense_db = scenario_sens - ref_sens
- [ ] 结果页展示基准/场景/差值

**验收标准**
- 同一band得到成对结果
- desense_db可解释、可复跑

---

### M4：稳定性与异常恢复（P1）

**目标**：结果可靠、失败可追踪。

**任务清单**
- [ ] 增加状态机守卫（Idle/Regist/Connected/Measuring）
- [ ] 失败分类（ATTACH_FAIL/MEASURE_FAIL/TIMEOUT）
- [ ] 重试策略（次数、间隔、终止条件）
- [ ] 失败结果落库并标注原因

**验收标准**
- 失败不假通过
- 错误可定位、可复盘

---

### M5：扩展能力（P2）

**目标**：支持多band/多信道/多场景。

**任务清单**
- [ ] 扩展 channel_mode（single/scan/three_channel）
- [ ] 扩展场景（camera/cpu/charging等）
- [ ] 报告模板固化（CSV/JSON/页面）

**验收标准**
- 新band主要改配置，不改核心流程

---

## 3. 模块分工（开发视角）

### A. 仪表驱动层（backend driver）

**目标**：命令可维护、可追踪。

**接口建议**
- `apply_setup()`
- `wait_for_registration()`
- `start_call()`
- `prepare_bler_measurement()`
- `measure_bler_once()`
- `measure_sensitivity()`

---

### B. 流程编排层（sequencer）

**目标**：流程稳定、状态可控。

**核心能力**
- 状态机驱动
- 场景与band循环
- 超时重试与失败标注

---

### C. 实验室分步页（/lab）

**目标**：联调快、定位快。

**要求**
- 每步显示SCPI命令与原始返回
- 显示解析后的状态（CALLSTAT、BLER）
- 支持单点与扫功率参数配置

---

### D. 正式测试入口（test plan）

**目标**：一键执行、可复现。

**要求**
- YAML计划参数化
- 结果结构化落库
- 支持后续报告导出

---

## 4. 参数与配置规范（v1）

- `target_bler: 0.05`
- `power_sweep.start_dbm / stop_dbm / step_db`
- `measurements_per_step`
- `attach_timeout_s / attach_retry_count`
- `band_checklist` 定义信道模式

---

## 5. 风险与应对

- 风险：CALLSTAT与文档不一致  
  对策：支持多注册码（2/6）

- 风险：BLER命令上下文依赖  
  对策：固定前置链路（CALLSA + TESTPRM + TPUT_MEAS + SAMPLE）

- 风险：测量未完成即读取  
  对策：统一采用SWP同步语义

---

## 6. 执行节奏（建议）

- Day 1：M1
- Day 2：M2
- Day 3：M3
- Day 4-5：M4
- Day 6+：M5

---

## 7. 待你确认/修改的决策位

- [ ] 首版是否只做 `B3 single`
- [ ] 首版场景是否只做 `reference + lcd_on`
- [ ] `TPUT_SAMPLE` 默认值（建议1000）
- [ ] 扫功率范围（建议 -85 到 -95，步进1或2）
- [ ] attach重试次数（建议2）
- [ ] M4是否与M3并行（建议并行）

---

## 8. 变更记录

- v1（2026-07-08）：创建初版框架与步骤，用于对齐开发节奏。

