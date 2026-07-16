package com.emc.feature.wifi

import android.content.Context
import android.net.wifi.WifiManager
import com.emc.common.base.TestModule
import com.emc.common.base.TestStatus
import dagger.hilt.android.qualifiers.ApplicationContext
import javax.inject.Inject
import javax.inject.Singleton

/** V2.0 - WiFi 扫描测试 */
@Singleton
class WifiScanTestModule @Inject constructor(
    @ApplicationContext private val context: Context
) : TestModule {
    override val id = "wifi_scan"
    override val name = "WiFi 扫描"
    @Volatile private var running = false

    override fun start() {
        running = true
        val wifi = context.applicationContext.getSystemService(Context.WIFI_SERVICE) as WifiManager
        @Suppress("DEPRECATION")
        wifi.startScan()
    }

    override fun stop() { running = false }
    override fun getStatus() = if (running) TestStatus.RUNNING else TestStatus.IDLE
}
