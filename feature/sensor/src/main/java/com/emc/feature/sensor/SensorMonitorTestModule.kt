package com.emc.feature.sensor

import android.content.Context
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import com.emc.common.base.TestModule
import com.emc.common.base.TestStatus
import dagger.hilt.android.qualifiers.ApplicationContext
import javax.inject.Inject
import javax.inject.Singleton

@Singleton
class SensorMonitorTestModule @Inject constructor(
    @ApplicationContext private val context: Context
) : TestModule, SensorEventListener {

    override val id = "sensor"
    override val name = "传感器"
    @Volatile private var running = false
    private val sensorManager = context.getSystemService(Context.SENSOR_SERVICE) as SensorManager

    override fun start() {
        running = true
        sensorManager.getDefaultSensor(Sensor.TYPE_ACCELEROMETER)?.let {
            sensorManager.registerListener(this, it, SensorManager.SENSOR_DELAY_NORMAL)
        }
    }

    override fun stop() {
        running = false
        sensorManager.unregisterListener(this)
    }

    override fun getStatus() = if (running) TestStatus.RUNNING else TestStatus.IDLE
    override fun onSensorChanged(event: SensorEvent?) {}
    override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) {}
}
