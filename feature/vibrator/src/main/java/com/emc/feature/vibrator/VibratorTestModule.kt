package com.emc.feature.vibrator

import android.content.Context
import android.os.Build
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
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
        // 长振：保持持续振动，直到 stop() 主动取消
        val effect = VibrationEffect.createWaveform(longArrayOf(0, 1_000), 0)
        vibrator.vibrate(effect)
    }

    override fun stop() {
        running = false
        vibrator.cancel()
    }

    override fun getStatus() = if (running) TestStatus.RUNNING else TestStatus.IDLE
}
