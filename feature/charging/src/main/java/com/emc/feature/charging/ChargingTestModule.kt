package com.emc.feature.charging

import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.BatteryManager
import com.emc.common.base.TestModule
import com.emc.common.base.TestStatus
import dagger.hilt.android.qualifiers.ApplicationContext
import javax.inject.Inject
import javax.inject.Singleton

@Singleton
class ChargingTestModule @Inject constructor(
    @ApplicationContext private val context: Context
) : TestModule {
    override val id = "charging"
    override val name = "充电监测"
    @Volatile private var running = false

    override fun start() {
        running = true
        context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
    }

    override fun stop() { running = false }

    override fun getStatus(): TestStatus {
        if (!running) return TestStatus.IDLE
        val intent = context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        val status = intent?.getIntExtra(BatteryManager.EXTRA_STATUS, -1) ?: -1
        return when (status) {
            BatteryManager.BATTERY_STATUS_CHARGING,
            BatteryManager.BATTERY_STATUS_FULL -> TestStatus.RUNNING
            else -> TestStatus.RUNNING
        }
    }
}
