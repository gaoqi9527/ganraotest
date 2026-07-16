package com.emc.feature.gps

import android.annotation.SuppressLint
import android.content.Context
import android.location.LocationManager
import com.emc.common.base.TestModule
import com.emc.common.base.TestStatus
import dagger.hilt.android.qualifiers.ApplicationContext
import javax.inject.Inject
import javax.inject.Singleton

/** V2.0 - GPS 定位测试 */
@Singleton
class GpsTestModule @Inject constructor(
    @ApplicationContext private val context: Context
) : TestModule {
    override val id = "gps"
    override val name = "GPS 定位"
    @Volatile private var running = false

    @SuppressLint("MissingPermission")
    override fun start() {
        running = true
        val lm = context.getSystemService(Context.LOCATION_SERVICE) as LocationManager
        lm.getLastKnownLocation(LocationManager.GPS_PROVIDER)
    }

    override fun stop() { running = false }
    override fun getStatus() = if (running) TestStatus.RUNNING else TestStatus.IDLE
}
