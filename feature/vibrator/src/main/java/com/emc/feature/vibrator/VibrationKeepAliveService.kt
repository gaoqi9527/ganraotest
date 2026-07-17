package com.emc.feature.vibrator

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager

/**
 * 灭屏时保持振动：前台服务与 PARTIAL_WAKE_LOCK 防止 CPU 休眠后振动被系统中止，
 * 并周期性重新下发短振动以覆盖部分设备的灭屏振动限制。
 */
class VibrationKeepAliveService : Service() {

    private val handler = Handler(Looper.getMainLooper())
    private var wakeLock: PowerManager.WakeLock? = null
    private val vibrator: Vibrator by lazy {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            (getSystemService(Context.VIBRATOR_MANAGER_SERVICE) as VibratorManager).defaultVibrator
        } else {
            @Suppress("DEPRECATION")
            getSystemService(Context.VIBRATOR_SERVICE) as Vibrator
        }
    }

    private val vibrateLoop = object : Runnable {
        override fun run() {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                vibrator.vibrate(VibrationEffect.createOneShot(PULSE_MS, VibrationEffect.DEFAULT_AMPLITUDE))
            } else {
                @Suppress("DEPRECATION")
                vibrator.vibrate(PULSE_MS)
            }
            handler.postDelayed(this, REISSUE_MS)
        }
    }

    override fun onCreate() {
        super.onCreate()
        startForeground(NOTIFICATION_ID, createNotification())
        val powerManager = getSystemService(POWER_SERVICE) as PowerManager
        wakeLock = powerManager.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "EMCTestTool:Vibration")
        wakeLock?.acquire()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        handler.removeCallbacks(vibrateLoop)
        handler.post(vibrateLoop)
        return START_STICKY
    }

    override fun onDestroy() {
        handler.removeCallbacks(vibrateLoop)
        vibrator.cancel()
        wakeLock?.let { if (it.isHeld) it.release() }
        wakeLock = null
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun createNotification(): Notification {
        val channelId = "emc_vibration"
        getSystemService(NotificationManager::class.java).createNotificationChannel(
            NotificationChannel(channelId, "EMC 振动测试", NotificationManager.IMPORTANCE_LOW)
        )
        return Notification.Builder(this, channelId)
            .setContentTitle("EMC 振动测试运行中")
            .setContentText("灭屏后持续振动")
            .setSmallIcon(android.R.drawable.ic_lock_silent_mode_off)
            .build()
    }

    companion object {
        private const val NOTIFICATION_ID = 1002
        private const val PULSE_MS = 1_500L
        private const val REISSUE_MS = 1_200L
    }
}
