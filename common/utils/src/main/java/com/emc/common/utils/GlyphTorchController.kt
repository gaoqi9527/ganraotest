package com.emc.common.utils

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.provider.Settings

/**
 * Nothing 灯带（Glyph 手电筒）控制。
 * 依赖系统全局设置 glyph_long_torch_enable，需 adb 授予 WRITE_SECURE_SETTINGS。
 */
object GlyphTorchController {

    const val SETTING_KEY = "glyph_long_torch_enable"
    const val GRANT_CMD =
        "adb shell pm grant com.emc.testtool android.permission.WRITE_SECURE_SETTINGS"

    fun hasSecureWritePermission(context: Context): Boolean {
        return context.checkSelfPermission(Manifest.permission.WRITE_SECURE_SETTINGS) ==
            PackageManager.PERMISSION_GRANTED
    }

    /** 未授权时返回给 UI 展示的一次性配置说明 */
    fun setupHint(context: Context): String? {
        if (hasSecureWritePermission(context)) return null
        return "灯带常亮需先执行（电脑连接手机，仅需一次）：\n$GRANT_CMD"
    }

    sealed class SetResult {
        data object Ok : SetResult()
        data class Fail(val reason: String) : SetResult()
    }

    fun setEnabled(context: Context, enabled: Boolean): SetResult {
        if (!hasSecureWritePermission(context)) {
            return SetResult.Fail("未授予 WRITE_SECURE_SETTINGS")
        }
        return try {
            val want = if (enabled) 1 else 0
            Settings.Global.putInt(context.contentResolver, SETTING_KEY, want)
            val got = Settings.Global.getInt(context.contentResolver, SETTING_KEY, -1)
            if (got == want) {
                SetResult.Ok
            } else {
                SetResult.Fail("设置未生效，请确认 Nothing 机型且系统支持 Glyph 手电筒")
            }
        } catch (e: SecurityException) {
            SetResult.Fail("无权限写入系统设置")
        } catch (e: Exception) {
            SetResult.Fail(e.message ?: "写入失败")
        }
    }
}
