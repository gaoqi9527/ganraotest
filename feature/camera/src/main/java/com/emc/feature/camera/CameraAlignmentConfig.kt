package com.emc.feature.camera

import android.hardware.camera2.CaptureRequest
import android.util.Range
import androidx.camera.camera2.interop.Camera2Interop
import androidx.camera.camera2.interop.ExperimentalCamera2Interop
import androidx.camera.core.Preview
import androidx.camera.video.Quality
import androidx.camera.video.QualitySelector
import androidx.camera.video.Recorder
import androidx.camera.video.VideoCapture

/**
 * 与 Nothing 系统相机默认 1080p 录像参数对齐（基于 A069P log 实测）。
 * 目标：FHD / 30fps / H.264 17Mbps / 录音，便于 Desense 压测复现 MIPI 干扰场景。
 */
object CameraAlignmentConfig {

    const val VIDEO_WIDTH = 1920
    const val VIDEO_HEIGHT = 1080
    const val FPS = 30
    const val VIDEO_BITRATE = 17_000_000

    val FPS_RANGE: Range<Int> = Range(FPS, FPS)

    val PARAMS_LABEL: String =
        "${VIDEO_WIDTH}x${VIDEO_HEIGHT} ${FPS}fps H.264 ${VIDEO_BITRATE / 1_000_000}Mbps"

    @OptIn(ExperimentalCamera2Interop::class)
    fun buildAlignedRecorder(): Recorder {
        return Recorder.Builder()
            .setQualitySelector(QualitySelector.from(Quality.FHD))
            .setTargetVideoEncodingBitRate(VIDEO_BITRATE)
            .build()
    }

    @OptIn(ExperimentalCamera2Interop::class)
    fun buildAlignedVideoCapture(recorder: Recorder): VideoCapture<Recorder> {
        val builder = VideoCapture.Builder(recorder)
            .setTargetFrameRate(FPS_RANGE)
        applyAeFpsRange(builder)
        return builder.build()
    }

    @OptIn(ExperimentalCamera2Interop::class)
    fun buildAlignedPreview(): Preview {
        val builder = Preview.Builder()
        applyAeFpsRange(builder)
        return builder.build()
    }

    @OptIn(ExperimentalCamera2Interop::class)
    private fun applyAeFpsRange(builder: Preview.Builder) {
        Camera2Interop.Extender(builder)
            .setCaptureRequestOption(
                CaptureRequest.CONTROL_AE_TARGET_FPS_RANGE,
                FPS_RANGE
            )
    }

    @OptIn(ExperimentalCamera2Interop::class)
    private fun applyAeFpsRange(builder: VideoCapture.Builder<Recorder>) {
        Camera2Interop.Extender(builder)
            .setCaptureRequestOption(
                CaptureRequest.CONTROL_AE_TARGET_FPS_RANGE,
                FPS_RANGE
            )
    }
}
