# EMC Test Tool

EMC 实验室可扩展测试平台，支持 Android 13/14 长期老化测试。

## 工程结构

```
EMCTestTool/
├── app/                 # 应用入口
├── common/              # 基础库 (base/utils/logger/permission)
├── domain/              # 领域模型与接口
├── data/                # Repository 实现
├── feature/             # 各测试模块 (可插拔)
├── automation/          # 场景调度 + ADB 控制
└── ui/                  # Compose 界面
```

## 版本规划

| 版本 | 功能 |
|------|------|
| V1.0 | 亮屏、灭屏、音乐、CPU满载、前/后摄录像、闪光灯 |
| V2.0 | WiFi扫描、蓝牙扫描、GPS |
| V3.0 | 自动循环、ADB远程控制、CSV日志导出 |
| V4.0 | MQTT控制、PC端联动、多机同步 |

## 新增测试项

1. 在 `feature/` 下新建模块，实现 `TestModule` 接口
2. 在 Hilt Module 中添加 `@IntoMap @StringKey("your_id")` 绑定
3. 在 `app/build.gradle.kts` 中添加模块依赖

无需修改主框架代码。

## ADB 控制

```bash
# 启动单项测试
adb shell am broadcast -a com.emc.test.START --es module cpu_stress

# 停止所有测试
adb shell am broadcast -a com.emc.test.STOP

# 启动自动循环场景
adb shell am broadcast -a com.emc.test.SCENARIO

# 灭屏 (普通应用)
adb shell input keyevent 26
```

可用 module id: `screen_on`, `screen_off`, `cpu_stress`, `music`, `front_camera`, `rear_camera`, `flashlight`, `glyph_torch`, `vibrator`, `wifi_scan`, `bluetooth_scan`, `gps`

### 灯带常亮（首次必做）

灯带通过系统设置 `glyph_long_torch_enable` 控制，普通安装**不会**自动获得写权限。每台测试机连接电脑后执行**一次**：

```bash
adb shell pm grant com.emc.testtool android.permission.WRITE_SECURE_SETTINGS
```

授权后 App 内点「灯带常亮」即可；未授权时首页会显示黄色提示条。

### 相机对齐模式（前摄/后摄录像）

前摄、后摄录像默认启用**对齐模式**，参数与 Nothing 系统相机 1080p 默认录像一致：

- 分辨率：1920×1080（FHD）
- 帧率：30fps（锁定 AE target fps）
- 编码：H.264，17Mbps
- 音频：已授权麦克风时录制 AAC

前摄在 A069P 上已 log 验证 CSIPHY Datarate 与系统相机一致（~1.28 Gbps），适用于 MIPI Desense 压测。后摄建议首次使用时抓 log 确认。

关闭对齐（调试用）：启动 Activity 时传 `extra_align_mode=false`。

## 日志

日志路径: `/data/local/tmp/emc/emc_log_YYYY-MM-DD.csv`

格式: `time,module,cpu,temp,battery,memory,current,status,message`

拉取日志:
```bash
adb pull /data/local/tmp/emc/ ./
```

## 构建

```bash
./gradlew assembleDebug
```

## 灭屏说明

- 普通应用: 使用 `adb shell input keyevent 26`
- Device Owner: 激活 Device Admin 后可调用 `lockNow()`

## 默认自动场景

亮屏 5min → 音乐 5min → CPU满载 10min → 前摄 10min → 后摄 10min → 循环
