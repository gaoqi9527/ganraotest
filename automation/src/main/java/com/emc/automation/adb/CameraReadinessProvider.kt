package com.emc.automation.adb

import android.content.ContentProvider
import android.content.ContentValues
import android.database.Cursor
import android.database.MatrixCursor
import android.net.Uri
import com.emc.common.base.CameraReadinessContract

/**
 * 只读导出相机场景就绪状态，供平台通过 `adb shell content query` 轮询。
 */
class CameraReadinessProvider : ContentProvider() {

    override fun onCreate(): Boolean = true

    override fun query(
        uri: Uri,
        projection: Array<out String>?,
        selection: String?,
        selectionArgs: Array<out String>?,
        sortOrder: String?
    ): Cursor {
        val context = context ?: return MatrixCursor(COLUMNS)
        val prefs = context.getSharedPreferences(
            CameraReadinessContract.PREFS_NAME,
            android.content.Context.MODE_PRIVATE
        )
        return MatrixCursor(COLUMNS).apply {
            addRow(
                arrayOf(
                    prefs.getString(CameraReadinessContract.KEY_MODULE_ID, "") ?: "",
                    prefs.getString(CameraReadinessContract.KEY_STATE, CameraReadinessContract.STATE_IDLE)
                        ?: CameraReadinessContract.STATE_IDLE,
                    prefs.getString(CameraReadinessContract.KEY_DETAIL, "") ?: "",
                    prefs.getLong(CameraReadinessContract.KEY_UPDATED_AT_MS, 0L)
                )
            )
        }
    }

    override fun getType(uri: Uri): String = "vnd.android.cursor.item/vnd.emc.camera-status"

    override fun insert(uri: Uri, values: ContentValues?): Uri? = null

    override fun delete(uri: Uri, selection: String?, selectionArgs: Array<out String>?): Int {
        val context = context ?: return 0
        context.getSharedPreferences(
            CameraReadinessContract.PREFS_NAME,
            android.content.Context.MODE_PRIVATE
        ).edit().clear().apply()
        return 1
    }

    override fun update(
        uri: Uri,
        values: ContentValues?,
        selection: String?,
        selectionArgs: Array<out String>?
    ): Int = 0

    companion object {
        private val COLUMNS = arrayOf(
            CameraReadinessContract.KEY_MODULE_ID,
            CameraReadinessContract.KEY_STATE,
            CameraReadinessContract.KEY_DETAIL,
            CameraReadinessContract.KEY_UPDATED_AT_MS
        )
    }
}
