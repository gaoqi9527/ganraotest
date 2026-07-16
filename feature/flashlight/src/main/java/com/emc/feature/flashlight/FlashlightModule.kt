package com.emc.feature.flashlight

import android.content.Context
import android.hardware.camera2.CameraManager
import com.emc.common.base.TestModule
import com.emc.common.base.TestStatus
import dagger.hilt.android.qualifiers.ApplicationContext
import javax.inject.Inject
import javax.inject.Singleton

@Singleton
class FlashlightModule @Inject constructor(
    @ApplicationContext private val context: Context
) : TestModule {

    override val id = "flashlight"
    override val name = "闪光灯"

    private val cameraManager = context.getSystemService(Context.CAMERA_SERVICE) as CameraManager
    private var cameraId: String? = null

    @Volatile
    private var running = false

    override fun start() {
        if (running) return
        running = true
        cameraId = cameraManager.cameraIdList.firstOrNull { id ->
            cameraManager.getCameraCharacteristics(id)
                .get(android.hardware.camera2.CameraCharacteristics.FLASH_INFO_AVAILABLE) == true
        }
        cameraId?.let { cameraManager.setTorchMode(it, true) }
    }

    override fun stop() {
        running = false
        cameraId?.let { cameraManager.setTorchMode(it, false) }
    }

    override fun getStatus(): TestStatus {
        return if (running) TestStatus.RUNNING else TestStatus.IDLE
    }
}
