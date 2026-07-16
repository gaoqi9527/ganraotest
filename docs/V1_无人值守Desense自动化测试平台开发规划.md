# 无人值守 Desense 自动化测试平台 V1.0 开发规划

## 一、项目目标

### 当前人工测试流程
配置MT8821C
↓
手机驻网
↓
起呼
↓
手动降功率
↓
观察BLER
↓
记录灵敏度
↓
切换信道
↓
切换Band
↓
切换场景
↓
重复

### V1.0目标
实现：
MT8821C
+
Android手机
+
ADB控制
+
EMC场景APK
+
自动探底算法
+
自动恢复机制
+
自动生成报告

最终达到：
下班点击开始
↓
自动运行12小时
↓
全Band × 全场景
↓
自动探底
↓
自动恢复
↓
自动生成Excel
↓
第二天直接查看结果

## 二、总体架构

DesenseAutoPlatform

├─ Instrument Layer
│
├─ Phone Layer
│
├─ Test Engine
│
├─ Recovery Engine
│
├─ Data Engine
│
└─ UI Layer

### 1. Instrument Layer（仪表层）
负责控制MT8821C。
未来预留：
MT8821C
CMW500
CMX500
统一接口。

### 2. Phone Layer（手机层）
负责：
ADB控制
场景APK控制
手机状态监控

### 3. Test Engine（测试引擎）
负责：
Band执行
Channel执行
灵敏度搜索
场景执行

### 4. Recovery Engine（恢复引擎）
负责：
驻网失败恢复
掉话恢复
ADB恢复
仪表恢复

### 5. Data Engine（数据层）
负责：
SQLite
CSV
Excel

### 6. UI Layer（界面层）
V1.0建议：
FastAPI
+
React
优先保证功能。
界面后期再优化。

## 三、目录结构建议

src/

├─ instrument/
│   └─ mt8821c.py
│
├─ phone/
│   ├─ adb.py
│   ├─ device.py
│   └─ scenes/
│
├─ engine/
│   ├─ search/
│   ├─ runner/
│   ├─ recovery/
│   └─ scheduler/
│
├─ config/
│
├─ data/
│
├─ report/
│
└─ ui/

## 四、开发阶段规划

### Phase 1：MT8821C Driver
目标
彻底拿下MT8821C控制。

必须实现接口
connect()
disconnect()
reset()
set_band()
set_channel()
set_loss()
set_sim()
start_cell()
stop_cell()
attach_check()
start_call()
end_call()
read_bler()
read_rsrp()
read_tx_power()
capture_screen()

验收标准
脚本启动
↓
Band3
↓
Channel1575
↓
Start Cell
↓
手机驻网
↓
Start Call
↓
成功率100%

### Phase 2：配置系统
目标
消灭所有硬编码。

band.yaml
Band1:
  low: 0
  mid: 300
  high: 599

Band3:
  low: 1200
  mid: 1575
  high: 1949

Band5:
  low: 2400
  mid: 2525
  high: 2649

instrument.yaml
loss: 25
mcc: "001"
mnc: "01"
sim_profile: "SIM1"

验收标准
修改配置文件
↓
无需修改代码
↓
直接生效

### Phase 3：探底引擎重构
目标
把现有算法抽象成通用引擎。

SearchEngine
class SearchEngine:
    search()

支持模式
粗扫
LinearSearch

二分
BinarySearch

精扫
FineSearch

输出
{
    "sensitivity": -101.3,
    "bler": 4.5
}

验收标准
单信道连续测试10次
↓
结果波动可接受

### Phase 4：Band Runner
目标
实现单Band自动执行。

流程
Band3
Low
↓
Attach
↓
Call
↓
Search
↓
Save

Mid
↓
Attach
↓
Call
↓
Search
↓
Save

High
↓
Attach
↓
Call
↓
Search
↓
Save

接口
run_band(3)

输出
Band,Channel,Sensitivity
3,Low,-101.5
3,Mid,-102.1
3,High,-100.9

验收标准
Band3 LMH
无人干预跑通

### Phase 5：全Band Runner
目标
实现全Band自动测试。

支持Band
B1
B3
B5
B8
B34
B39
B40
B41

流程
Band1 LMH
↓
Band3 LMH
↓
Band5 LMH
↓
...

验收标准
一晚上跑完整个Band列表

### Phase 6：Recovery Engine
目标
实现无人值守能力。

状态机
IDLE
CONFIG
ATTACH
CALL
SEARCH
SAVE
RECOVERY
FAIL
DONE

RecoveryManager
Attach失败
recover_attach()
流程：
重新驻网
↓
重新起呼

Call掉线
recover_call()

ADB失联
recover_adb()

仪表断连
recover_instrument()

手机异常
recover_phone()
流程：
adb reboot

恢复等级
Level1 重新Attach
Level2 重新Call
Level3 重启场景
Level4 重启手机
Level5 重连仪表

验收标准
模拟异常
↓
自动恢复
↓
继续测试

### Phase 7：场景管理系统
目标
接入EMC场景APK。

统一接口
start()
stop()
check()

场景列表
Idle
ScreenOn
ScreenOff
CPU
Music
FrontCamera
RearCamera
Flash
WiFi
Bluetooth
GPS

验收标准
脚本控制启动
↓
验证场景成功运行
↓
自动停止

### Phase 8：Band × Scenario矩阵
目标
实现真正Desense自动化。

自动生成任务
Band1 × Idle
Band1 × CPU
Band1 × Music
Band1 × Camera
Band3 × Idle
Band3 × CPU
...

任务结构
Task(
    band=3,
    channel="Mid",
    scenario="Camera"
)

验收标准
Band × Scenario 自动遍历

### Phase 9：结果数据库
目标
统一管理结果。

SQLite表
Task（任务信息）
Result（测试结果）
Log（运行日志）
Recovery（恢复记录）

保存字段
Band
Channel
Scenario
Sensitivity
Duration
RetryCount
RecoveryCount
Timestamp

### Phase 10：Excel报告
目标
自动生成实验室报告。

原始数据
Band
Channel
Scenario
Sensitivity

自动计算
Desense = Scenario Sensitivity - Idle Sensitivity

示例
B3 Mid Idle      -101.5
B3 Mid Camera     -98.0
Desense = 3.5dB

自动输出
Summary
Band Summary
Scenario Summary
Worst Case Top10
Desense Ranking

验收标准
测试结束
↓
自动生成Excel

### Phase 11：12小时长稳验证
目标
验证平台无人值守能力。

测试内容
全Band
全场景
连续运行12小时

验证指标
成功率
掉线次数
恢复次数
失败次数
总耗时

验收标准
晚上启动
↓
第二天自动出结果

### Phase 12：V2.0扩展（暂不开发）
V1.0稳定后再考虑。

功能扩展
CMW500支持
CMX500支持
多手机并行
多仪表并行
任务调度
Web远程控制
邮件通知
数据库服务器
统计分析平台

## 五、最终开发顺序（执行路线图）
① MT8821C Driver
↓
② 配置系统
↓
③ 探底引擎重构
↓
④ Band Runner（LMH）
↓
⑤ 全Band Runner
↓
⑥ Recovery Engine
↓
⑦ 场景管理系统
↓
⑧ Band × Scenario矩阵
↓
⑨ SQLite结果库
↓
⑩ Excel报告
↓
⑪ 12小时长稳验证

## 六、V1.0完成定义（Definition of Done）
满足以下条件即视为V1.0完成：
MT8821C自动控制      √
ADB自动控制         √
场景自动切换         √
Band自动切换         √
LMH自动测试          √
灵敏度自动探底       √
异常自动恢复         √
SQLite结果保存       √
Excel自动报告        √
连续运行12小时       √

最终实现：
下班点击开始
↓
全Band × 全场景
↓
自动探底
↓
自动恢复
↓
自动生成Excel
↓
第二天直接查看结果

---

备注：
本文件作为 V1.0 研发主基线，所有开发任务、验收、偏差说明均需对照本计划执行。
