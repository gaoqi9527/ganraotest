package com.emc.feature.camera

import android.Manifest
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.view.Gravity
import android.view.WindowManager
import android.widget.FrameLayout
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.camera.core.Camera
import androidx.camera.core.CameraSelector
import androidx.camera.core.ZoomState
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.video.FileOutputOptions
import androidx.camera.video.Recorder
import androidx.camera.video.Recording
import androidx.camera.video.VideoCapture
import androidx.camera.video.VideoRecordEvent
import androidx.camera.view.PreviewView
import com.emc.common.base.CameraReadinessContract
import androidx.core.content.ContextCompat
import androidx.lifecycle.Observer
import java.io.File

class CameraPreviewActivity : ComponentActivity() {

    private lateinit var previewView: PreviewView
    private var recording: Recording? = null
    private var videoCapture: VideoCapture<Recorder>? = null
    private var running = false
    private var stopNotified = false
    private var moduleId: String = "camera"
    private var moduleName: String = "摄像头录像"
    private var lensFacing: Int = CameraSelector.LENS_FACING_BACK
    private var previewOnly: Boolean = false
    private var zoomMode: String? = null
    private var zoomApplied = false
    private var alignMode: Boolean = true
    private var previewStreaming = false
    private var zoomReady = false
    private var recordingStarted = false
    private var readyNotified = false

    private val stopReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            val target = intent?.getStringExtra(EXTRA_MODULE_ID)
            if (target == null || target == moduleId) {
                stopRecordingAndFinish()
            }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        readLaunchIntent(intent)
        reportReadiness(CameraReadinessContract.STATE_STARTING)

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O_MR1) {
            setShowWhenLocked(true)
            setTurnScreenOn(true)
        }
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)

        setupUi()
        observePreviewStream()
        registerStopReceiver()
        startCamera()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        stopRecording()
        runCatching {
            ProcessCameraProvider.getInstance(this).get().unbindAll()
        }
        readLaunchIntent(intent)
        previewStreaming = false
        zoomApplied = false
        zoomReady = false
        recordingStarted = false
        readyNotified = false
        reportReadiness(CameraReadinessContract.STATE_STARTING)
        startCamera()
    }

    private fun readLaunchIntent(intent: Intent) {
        lensFacing = intent.getIntExtra(EXTRA_LENS_FACING, CameraSelector.LENS_FACING_BACK)
        moduleId = intent.getStringExtra(EXTRA_MODULE_ID) ?: moduleId
        moduleName = intent.getStringExtra(EXTRA_MODULE_NAME) ?: moduleName
        previewOnly = intent.getBooleanExtra(EXTRA_PREVIEW_ONLY, false)
        zoomMode = intent.getStringExtra(EXTRA_ZOOM_MODE)
        alignMode = intent.getBooleanExtra(EXTRA_ALIGN_MODE, true)
    }

    override fun onDestroy() {
        stopRecording()
        runCatching {
            ProcessCameraProvider.getInstance(this).get().unbindAll()
        }
        notifyStoppedIfNeeded()
        unregisterReceiver(stopReceiver)
        super.onDestroy()
    }

    private fun setupUi() {
        previewView = PreviewView(this).apply {
            implementationMode = PreviewView.ImplementationMode.COMPATIBLE
        }
        val title = TextView(this).apply {
            text = if (previewOnly) "$moduleName 预览中..." else "$moduleName 录制中..."
            setTextColor(0xFFFFFFFF.toInt())
            textSize = 16f
            setBackgroundColor(0x66000000)
            setPadding(24, 16, 24, 16)
        }
        val root = FrameLayout(this)
        root.addView(
            previewView,
            FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT
            )
        )
        root.addView(
            title,
            FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.WRAP_CONTENT,
                FrameLayout.LayoutParams.WRAP_CONTENT
            ).apply {
                gravity = Gravity.TOP or Gravity.CENTER_HORIZONTAL
                topMargin = 48
            }
        )
        setContentView(root)
    }

    private fun registerStopReceiver() {
        val filter = IntentFilter(ACTION_STOP_RECORDING)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            registerReceiver(stopReceiver, filter, Context.RECEIVER_NOT_EXPORTED)
        } else {
            @Suppress("DEPRECATION")
            registerReceiver(stopReceiver, filter)
        }
    }

    private fun startCamera() {
        val cameraProviderFuture = ProcessCameraProvider.getInstance(this)
        cameraProviderFuture.addListener({
            val provider = cameraProviderFuture.get()
            provider.unbindAll()

            val preview = if (alignMode && !previewOnly) {
                CameraAlignmentConfig.buildAlignedPreview()
            } else {
                androidx.camera.core.Preview.Builder().build()
            }.apply {
                setSurfaceProvider(previewView.surfaceProvider)
            }

            bindCamera(provider, preview)
        }, ContextCompat.getMainExecutor(this))
    }

    private fun bindCamera(provider: ProcessCameraProvider, preview: androidx.camera.core.Preview) {
        val selector = CameraSelector.Builder()
            .requireLensFacing(lensFacing)
            .build()
        try {
            provider.unbindAll()
            if (previewOnly) {
                val camera = provider.bindToLifecycle(this, selector, preview)
                applyZoomMode(camera)
            } else {
                videoCapture = if (alignMode) {
                    val recorder = CameraAlignmentConfig.buildAlignedRecorder()
                    CameraAlignmentConfig.buildAlignedVideoCapture(recorder)
                } else {
                    val recorder = androidx.camera.video.Recorder.Builder()
                        .setQualitySelector(
                            androidx.camera.video.QualitySelector.from(
                                androidx.camera.video.Quality.FHD
                            )
                        )
                        .build()
                    VideoCapture.withOutput(recorder)
                }
                val camera = provider.bindToLifecycle(this, selector, preview, videoCapture)
                applyZoomMode(camera)
                startRecordingLoop()
            }
        } catch (e: Exception) {
            reportReadiness(CameraReadinessContract.STATE_ERROR, e.message ?: "camera_bind_failed")
            finish()
        }
    }

    private fun observePreviewStream() {
        previewView.previewStreamState.observe(this) { state ->
            previewStreaming = state == PreviewView.StreamState.STREAMING
            notifyReadyIfComplete()
        }
    }

    private fun applyZoomMode(camera: Camera) {
        if (zoomMode.isNullOrEmpty()) {
            zoomReady = true
            notifyReadyIfComplete()
            return
        }
        val liveData = camera.cameraInfo.zoomState
        val current = liveData.value
        if (current != null) {
            applyZoomOnce(camera, current)
            return
        }
        // 只应用一次 zoom，避免 observe 里反复 setZoomRatio 造成死循环和 OOM
        val observer = object : Observer<ZoomState> {
            override fun onChanged(value: ZoomState) {
                if (zoomApplied) {
                    liveData.removeObserver(this)
                    return
                }
                applyZoomOnce(camera, value)
                liveData.removeObserver(this)
            }
        }
        liveData.observe(this, observer)
    }

    private fun applyZoomOnce(camera: Camera, zoomState: ZoomState) {
        if (zoomApplied) return
        zoomApplied = true
        val ratio = when (zoomMode) {
            ZOOM_MODE_WIDE -> zoomState.minZoomRatio
            ZOOM_MODE_TELE -> {
                // 拉到设备支持的最大倍率，兼容各机型不同的长焦切换阈值
                zoomState.maxZoomRatio
            }
            else -> return
        }
        val future = camera.cameraControl.setZoomRatio(ratio)
        future.addListener({
            runCatching { future.get() }
                .onSuccess {
                    zoomReady = true
                    notifyReadyIfComplete()
                }
                .onFailure {
                    reportReadiness(
                        CameraReadinessContract.STATE_ERROR,
                        "zoom_apply_failed: ${it.message ?: "unknown"}"
                    )
                }
        }, ContextCompat.getMainExecutor(this))
    }

    private fun startRecordingLoop() {
        if (running) return
        running = true
        startNextRecordingSegment()
    }

    private fun startNextRecordingSegment() {
        if (!running) return
        val capture = videoCapture ?: return
        val outputDir = File(getExternalFilesDir(null), "emc_video/$moduleId")
        outputDir.mkdirs()
        cleanupOldFiles(outputDir, maxFiles = 5)
        val outputFile = File(outputDir, "rec_${System.currentTimeMillis()}.mp4")
        val outputOptions = FileOutputOptions.Builder(outputFile).build()
        val pending = capture.output.prepareRecording(this, outputOptions)
        recording = (if (alignMode && canRecordAudio()) pending.withAudioEnabled() else pending)
            .start(ContextCompat.getMainExecutor(this)) { event ->
                if (event is VideoRecordEvent.Start) {
                    recordingStarted = true
                    notifyReadyIfComplete()
                }
                if (event is VideoRecordEvent.Finalize && running) {
                    if (!readyNotified && event.hasError()) {
                        reportReadiness(
                            CameraReadinessContract.STATE_ERROR,
                            "recording_start_failed: ${event.error}"
                        )
                    }
                    startNextRecordingSegment()
                }
            }
    }

    private fun notifyReadyIfComplete() {
        if (readyNotified) return
        val ready = if (previewOnly) {
            previewStreaming && zoomReady
        } else {
            previewStreaming && recordingStarted
        }
        if (ready) {
            readyNotified = true
            reportReadiness(CameraReadinessContract.STATE_READY)
        }
    }

    private fun reportReadiness(state: String, detail: String = "") {
        getSharedPreferences(CameraReadinessContract.PREFS_NAME, MODE_PRIVATE)
            .edit()
            .putString(CameraReadinessContract.KEY_MODULE_ID, moduleId)
            .putString(CameraReadinessContract.KEY_STATE, state)
            .putString(CameraReadinessContract.KEY_DETAIL, detail)
            .putLong(CameraReadinessContract.KEY_UPDATED_AT_MS, System.currentTimeMillis())
            .apply()
    }

    private fun cleanupOldFiles(dir: File, maxFiles: Int) {
        val files = dir.listFiles()?.sortedBy { it.lastModified() } ?: return
        if (files.size >= maxFiles) {
            files.take(files.size - maxFiles + 1).forEach { it.delete() }
        }
    }

    private fun stopRecording() {
        running = false
        recording?.stop()
        recording = null
    }

    private fun stopRecordingAndFinish() {
        stopRecording()
        notifyStoppedIfNeeded()
        finish()
    }

    private fun canRecordAudio(): Boolean {
        return ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) ==
            PackageManager.PERMISSION_GRANTED
    }

    private fun notifyStoppedIfNeeded() {
        if (stopNotified) return
        stopNotified = true
        sendBroadcast(Intent(ACTION_RECORDING_STOPPED).apply {
            setPackage(packageName)
            putExtra(EXTRA_MODULE_ID, moduleId)
        })
    }

    companion object {
        const val EXTRA_LENS_FACING = "extra_lens_facing"
        const val EXTRA_MODULE_ID = "extra_module_id"
        const val EXTRA_MODULE_NAME = "extra_module_name"
        const val EXTRA_PREVIEW_ONLY = "extra_preview_only"
        const val EXTRA_ZOOM_MODE = "extra_zoom_mode"
        /** 对齐系统相机 1080p/30fps/17Mbps；预览模块无需设置 */
        const val EXTRA_ALIGN_MODE = "extra_align_mode"
        const val ZOOM_MODE_WIDE = "wide"
        const val ZOOM_MODE_TELE = "tele"
        const val ACTION_STOP_RECORDING = "com.emc.camera.ACTION_STOP_RECORDING"
        const val ACTION_RECORDING_STOPPED = "com.emc.camera.ACTION_RECORDING_STOPPED"
    }
}
