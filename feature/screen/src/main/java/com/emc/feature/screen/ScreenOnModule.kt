package com.emc.feature.screen

import android.content.Context
import com.emc.common.base.TestModule
import com.emc.common.base.TestStatus
import dagger.hilt.android.qualifiers.ApplicationContext
import javax.inject.Inject
import javax.inject.Singleton

@Singleton
class ScreenOnModule @Inject constructor(
    @ApplicationContext private val context: Context
) : TestModule {

    override val id = "screen_on"
    override val name = "亮屏"

    @Volatile
    private var running = false

    override fun start() {
        running = true
        // 常亮由 MainActivity 统一保活；此处仅标记场景状态
    }

    override fun stop() {
        running = false
        // 不在此停止 ScreenKeepAliveService，避免老化切换场景时灭屏
    }

    override fun getStatus(): TestStatus {
        return if (running) TestStatus.RUNNING else TestStatus.IDLE
    }
}
