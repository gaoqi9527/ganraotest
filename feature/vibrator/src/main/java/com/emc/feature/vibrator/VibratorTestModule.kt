package com.emc.feature.vibrator

import android.content.Context
import android.os.Build
import android.os.Vibrator
import android.os.VibratorManager
import androidx.core.content.ContextCompat
import com.emc.common.base.TestModule
import com.emc.common.base.TestStatus
import dagger.hilt.android.qualifiers.ApplicationContext
import javax.inject.Inject
import javax.inject.Singleton

@Singleton
class VibratorTestModule @Inject constructor(
    @ApplicationContext private val context: Context
) : TestModule {
    override val id = "vibrator"
    override val name = "振动"
    @Volatile private var running = false
    private val vibrator: Vibrator by lazy {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            (context.getSystemService(Context.VIBRATOR_MANAGER_SERVICE) as VibratorManager).defaultVibrator
        } else {
            @Suppress("DEPRECATION")
            context.getSystemService(Context.VIBRATOR_SERVICE) as Vibrator
        }
    }

    override fun start() {
        if (running) return
        running = true
        // 灭屏时由前台服务周期重发振动，避免系统休眠后取消单次 waveform。
        ContextCompat.startForegroundService(
            context,
            android.content.Intent(context, VibrationKeepAliveService::class.java)
        )
    }

    override fun stop() {
        running = false
        context.stopService(android.content.Intent(context, VibrationKeepAliveService::class.java))
        vibrator.cancel()
    }

    override fun getStatus() = if (running) TestStatus.RUNNING else TestStatus.IDLE
}
