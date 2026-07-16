package com.emc.feature.screen

import android.app.admin.DevicePolicyManager
import android.content.ComponentName
import android.content.Context
import com.emc.common.base.TestModule
import com.emc.common.base.TestStatus
import dagger.hilt.android.qualifiers.ApplicationContext
import javax.inject.Inject
import javax.inject.Singleton

/**
 * 灭屏测试模块。
 * 若设备已设为 Device Owner，使用 lockNow()；否则需通过 ADB 发送 keyevent 26。
 */
@Singleton
class ScreenOffModule @Inject constructor(
    @ApplicationContext private val context: Context
) : TestModule {

    override val id = "screen_off"
    override val name = "灭屏"

    @Volatile
    private var running = false

    override fun start() {
        running = true
        lockScreen()
    }

    override fun stop() {
        running = false
    }

    override fun getStatus(): TestStatus {
        return if (running) TestStatus.RUNNING else TestStatus.IDLE
    }

    private fun lockScreen() {
        val dpm = context.getSystemService(Context.DEVICE_POLICY_SERVICE) as DevicePolicyManager
        val admin = ComponentName(context, EmcDeviceAdminReceiver::class.java)
        if (dpm.isAdminActive(admin)) {
            dpm.lockNow()
        }
        // 非 Device Owner 时，请使用: adb shell input keyevent 26
    }
}
