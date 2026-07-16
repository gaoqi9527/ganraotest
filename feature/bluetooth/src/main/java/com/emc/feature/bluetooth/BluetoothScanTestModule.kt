package com.emc.feature.bluetooth

import android.bluetooth.BluetoothAdapter
import android.content.Context
import com.emc.common.base.TestModule
import com.emc.common.base.TestStatus
import dagger.hilt.android.qualifiers.ApplicationContext
import javax.inject.Inject
import javax.inject.Singleton

/** V2.0 - 蓝牙扫描测试 */
@Singleton
class BluetoothScanTestModule @Inject constructor(
    @ApplicationContext private val context: Context
) : TestModule {
    override val id = "bluetooth_scan"
    override val name = "蓝牙扫描"
    @Volatile private var running = false

    override fun start() {
        running = true
        BluetoothAdapter.getDefaultAdapter()?.startDiscovery()
    }

    override fun stop() {
        running = false
        BluetoothAdapter.getDefaultAdapter()?.cancelDiscovery()
    }

    override fun getStatus() = if (running) TestStatus.RUNNING else TestStatus.IDLE
}
