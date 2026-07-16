package com.emc.common.logger

import android.content.Context
import com.emc.common.utils.SystemMonitor
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.Executors

/**
 * EMC 测试日志记录器。
 * 日志写入 /data/local/tmp/emc/，格式可直接导入 Excel 分析。
 */
class EmcLogger private constructor(
    private val context: Context
) {
    private val logDir = File("/data/local/tmp/emc")
    private val fallbackDir by lazy { File(context.filesDir, "emc_logs") }
    private val dateFormat = SimpleDateFormat("yyyy-MM-dd", Locale.US)
    private val timeFormat = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.US)
    private val executor = Executors.newSingleThreadExecutor()

    init {
        try {
            logDir.mkdirs()
            ensureHeader()
        } catch (_: Exception) {
            // 无法写入 /data/local/tmp 时，初始化阶段直接降级，避免应用启动崩溃
            ensureFallbackHeader()
        }
    }

    private fun getLogFile(): File {
        val date = dateFormat.format(Date())
        return File(logDir, "emc_log_$date.csv")
    }

    private fun ensureHeader() {
        val file = getLogFile()
        if (!file.exists() || file.length() == 0L) {
            file.appendText("time,module,cpu,temp,battery,memory,current,status,message\n")
        }
    }

    fun log(
        module: String,
        status: String,
        message: String = ""
    ) {
        executor.execute {
            try {
                ensureHeader()
                val cpu = SystemMonitor.getCpuUsagePercent()
                val temp = SystemMonitor.getCpuTemperature()
                val battery = SystemMonitor.getBatteryLevel(context)
                val memory = SystemMonitor.getMemoryUsagePercent(context)
                val current = SystemMonitor.getCurrentMa(context)
                val time = timeFormat.format(Date())
                val line = "$time,$module,${"%.1f".format(cpu)},${"%.1f".format(temp)}," +
                    "$battery,${"%.1f".format(memory)},$current,$status,\"$message\"\n"
                getLogFile().appendText(line)
            } catch (e: Exception) {
                // 降级到应用私有目录
                fallbackLog(module, status, message, e.message ?: "")
            }
        }
    }

    private fun fallbackLog(
        module: String,
        status: String,
        message: String,
        error: String
    ) {
        fallbackDir.mkdirs()
        val file = File(fallbackDir, "emc_log_${dateFormat.format(Date())}.csv")
        if (!file.exists()) {
            file.appendText("time,module,cpu,temp,battery,memory,current,status,message\n")
        }
        val time = timeFormat.format(Date())
        file.appendText("$time,$module,0,0,0,0,0,$status,\"$message (fallback: $error)\"\n")
    }

    private fun ensureFallbackHeader() {
        fallbackDir.mkdirs()
        val file = File(fallbackDir, "emc_log_${dateFormat.format(Date())}.csv")
        if (!file.exists() || file.length() == 0L) {
            file.appendText("time,module,cpu,temp,battery,memory,current,status,message\n")
        }
    }

    fun getLogDirectory(): File = logDir

    companion object {
        @Volatile
        private var instance: EmcLogger? = null

        fun getInstance(context: Context): EmcLogger {
            return instance ?: synchronized(this) {
                instance ?: EmcLogger(context.applicationContext).also { instance = it }
            }
        }
    }
}
