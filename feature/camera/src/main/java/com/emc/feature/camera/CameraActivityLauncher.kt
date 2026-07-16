package com.emc.feature.camera

import android.app.Activity
import android.content.Context
import android.content.Intent
import dagger.hilt.android.qualifiers.ApplicationContext
import java.lang.ref.WeakReference
import javax.inject.Inject
import javax.inject.Singleton

/**
 * 从可见 Activity 启动预览页，避免 ApplicationContext / BroadcastReceiver
 * 在 Android 14+ 上触发 Background Activity Launch 被系统拦截。
 */
@Singleton
class CameraActivityLauncher @Inject constructor(
    @ApplicationContext private val appContext: Context
) {
    private var activityRef: WeakReference<Activity>? = null

    fun bind(activity: Activity) {
        activityRef = WeakReference(activity)
    }

    fun unbind(activity: Activity) {
        if (activityRef?.get() === activity) {
            activityRef = null
        }
    }

    fun launch(intent: Intent): Boolean {
        val host = activityRef?.get()
        return if (host != null && !host.isFinishing) {
            host.startActivity(intent)
            true
        } else {
            // 无前台 Activity 时尽力启动（ADB 场景可能仍被系统限制）
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            runCatching { appContext.startActivity(intent); true }.getOrDefault(false)
        }
    }
}
