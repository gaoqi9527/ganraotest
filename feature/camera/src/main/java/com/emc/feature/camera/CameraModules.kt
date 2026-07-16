package com.emc.feature.camera

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.Build
import androidx.camera.core.CameraSelector
import com.emc.common.base.TestModule
import com.emc.common.base.TestStatus
import dagger.hilt.android.qualifiers.ApplicationContext
import javax.inject.Inject
import javax.inject.Singleton

/**
 * Camera 模块入口：
 * - 录像模块：拉起预览页并持续循环录像
 * - 预览模块：拉起预览页，仅显示画面不录像
 */
abstract class BaseCameraModule(
    @ApplicationContext protected val context: Context,
    private val activityLauncher: CameraActivityLauncher,
    private val lensFacing: Int,
    private val moduleId: String,
    private val moduleName: String,
    private val previewOnly: Boolean = false,
    private val zoomMode: String? = null,
    private val alignMode: Boolean = false
) : TestModule {

    override val id: String = moduleId
    override val name: String = moduleName

    @Volatile
    private var running = false
    private val stopStateReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            val stoppedId = intent?.getStringExtra(CameraPreviewActivity.EXTRA_MODULE_ID)
            if (stoppedId == moduleId) {
                running = false
            }
        }
    }

    init {
        val filter = IntentFilter(CameraPreviewActivity.ACTION_RECORDING_STOPPED)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            context.registerReceiver(stopStateReceiver, filter, Context.RECEIVER_NOT_EXPORTED)
        } else {
            @Suppress("DEPRECATION")
            context.registerReceiver(stopStateReceiver, filter)
        }
    }

    override fun start() {
        if (running) {
            stop()
        }
        val intent = Intent(context, CameraPreviewActivity::class.java).apply {
            putExtra(CameraPreviewActivity.EXTRA_LENS_FACING, lensFacing)
            putExtra(CameraPreviewActivity.EXTRA_MODULE_ID, moduleId)
            putExtra(CameraPreviewActivity.EXTRA_MODULE_NAME, moduleName)
            putExtra(CameraPreviewActivity.EXTRA_PREVIEW_ONLY, previewOnly)
            putExtra(CameraPreviewActivity.EXTRA_ZOOM_MODE, zoomMode)
            putExtra(CameraPreviewActivity.EXTRA_ALIGN_MODE, alignMode)
        }
        running = activityLauncher.launch(intent)
    }

    override fun stop() {
        running = false
        context.sendBroadcast(Intent(CameraPreviewActivity.ACTION_STOP_RECORDING).apply {
            setPackage(context.packageName)
            putExtra(CameraPreviewActivity.EXTRA_MODULE_ID, moduleId)
        })
    }

    override fun getStatus(): TestStatus {
        return if (running) TestStatus.RUNNING else TestStatus.IDLE
    }
}

@Singleton
class FrontCameraModule @Inject constructor(
    @ApplicationContext context: Context,
    launcher: CameraActivityLauncher
) : BaseCameraModule(
    context,
    launcher,
    CameraSelector.LENS_FACING_FRONT,
    "front_camera",
    "前摄录像",
    previewOnly = false,
    alignMode = true
)

@Singleton
class RearCameraModule @Inject constructor(
    @ApplicationContext context: Context,
    launcher: CameraActivityLauncher
) : BaseCameraModule(
    context,
    launcher,
    CameraSelector.LENS_FACING_BACK,
    "rear_camera",
    "后摄录像",
    previewOnly = false,
    alignMode = true
)

@Singleton
class WideAnglePreviewModule @Inject constructor(
    @ApplicationContext context: Context,
    launcher: CameraActivityLauncher
) : BaseCameraModule(
    context,
    launcher,
    CameraSelector.LENS_FACING_BACK,
    "wide_preview",
    "广角预览",
    previewOnly = true,
    zoomMode = CameraPreviewActivity.ZOOM_MODE_WIDE
)

@Singleton
class TelephotoPreviewModule @Inject constructor(
    @ApplicationContext context: Context,
    launcher: CameraActivityLauncher
) : BaseCameraModule(
    context,
    launcher,
    CameraSelector.LENS_FACING_BACK,
    "tele_preview",
    "长焦预览",
    previewOnly = true,
    zoomMode = CameraPreviewActivity.ZOOM_MODE_TELE
)
