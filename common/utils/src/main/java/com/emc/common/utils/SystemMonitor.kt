package com.emc.common.utils

import android.app.ActivityManager
import android.content.Context
import android.os.BatteryManager
import android.os.Build
import android.os.Process
import android.os.SystemClock
import java.io.File
import kotlin.math.max

/**
 * 系统监控工具，供日志与 UI 展示使用。
 */
object SystemMonitor {
    @Volatile
    private var lastCpuTimeMs: Long = 0L
    @Volatile
    private var lastWallTimeMs: Long = 0L

    fun getBatteryLevel(context: Context): Int {
        val bm = context.getSystemService(Context.BATTERY_SERVICE) as BatteryManager
        return bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY)
    }

    fun getBatteryTemperature(context: Context): Float {
        val intent = context.registerReceiver(
            null,
            android.content.IntentFilter(android.content.Intent.ACTION_BATTERY_CHANGED)
        )
        val temp = intent?.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, 0) ?: 0
        return temp / 10f
    }

    fun getCpuUsagePercent(): Float {
        return try {
            // Android 13/14 上普通应用无法读取 /proc/stat，改为计算本进程 CPU 占用
            val nowCpu = Process.getElapsedCpuTime()
            val nowWall = SystemClock.elapsedRealtime()
            val cores = Runtime.getRuntime().availableProcessors().coerceAtLeast(1)

            if (lastCpuTimeMs == 0L || lastWallTimeMs == 0L) {
                lastCpuTimeMs = nowCpu
                lastWallTimeMs = nowWall
                return 0f
            }

            val cpuDelta = max(0L, nowCpu - lastCpuTimeMs)
            val wallDelta = max(1L, nowWall - lastWallTimeMs)
            lastCpuTimeMs = nowCpu
            lastWallTimeMs = nowWall

            ((cpuDelta.toFloat() / (wallDelta * cores).toFloat()) * 100f).coerceIn(0f, 100f)
        } catch (_: Exception) {
            0f
        }
    }

    fun getCpuTemperature(): Float {
        val paths = listOf(
            "/sys/class/thermal/thermal_zone0/temp",
            "/sys/devices/virtual/thermal/thermal_zone0/temp"
        )
        for (path in paths) {
            try {
                val file = File(path)
                if (file.exists()) {
                    val raw = file.readText().trim().toFloatOrNull() ?: continue
                    return if (raw > 1000) raw / 1000f else raw
                }
            } catch (_: Exception) {
                // 尝试下一个路径
            }
        }
        return 0f
    }

    fun getMemoryUsagePercent(context: Context): Float {
        val am = context.getSystemService(Context.ACTIVITY_SERVICE) as ActivityManager
        val info = ActivityManager.MemoryInfo()
        am.getMemoryInfo(info)
        val total = info.totalMem.toFloat()
        val used = total - info.availMem
        return if (total > 0) (used / total) * 100f else 0f
    }

    fun getCurrentMa(context: Context): Int {
        val bm = context.getSystemService(Context.BATTERY_SERVICE) as BatteryManager
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.LOLLIPOP) {
            bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CURRENT_NOW) / 1000
        } else {
            0
        }
    }
}
