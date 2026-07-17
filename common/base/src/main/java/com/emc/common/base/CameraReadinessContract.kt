package com.emc.common.base

/** APK 相机场景与平台之间的就绪状态契约。 */
object CameraReadinessContract {
    const val PREFS_NAME = "emc_camera_readiness"
    const val KEY_MODULE_ID = "module_id"
    const val KEY_STATE = "state"
    const val KEY_DETAIL = "detail"
    const val KEY_UPDATED_AT_MS = "updated_at_ms"

    const val STATE_STARTING = "starting"
    const val STATE_READY = "ready"
    const val STATE_ERROR = "error"
    const val STATE_IDLE = "idle"

    const val AUTHORITY = "com.emc.testtool.camera-status"
    const val STATUS_PATH = "status"
}
