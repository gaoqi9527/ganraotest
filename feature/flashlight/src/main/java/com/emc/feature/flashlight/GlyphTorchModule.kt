package com.emc.feature.flashlight

import android.content.Context
import com.emc.common.base.TestModule
import com.emc.common.base.TestStatus
import com.emc.common.utils.GlyphTorchController
import dagger.hilt.android.qualifiers.ApplicationContext
import javax.inject.Inject
import javax.inject.Singleton

@Singleton
class GlyphTorchModule @Inject constructor(
    @ApplicationContext private val context: Context
) : TestModule {

    override val id = "glyph_torch"
    override val name = "灯带常亮"

    @Volatile
    private var running = false

    @Volatile
    private var lastError: String? = null

    override fun start() {
        when (val r = GlyphTorchController.setEnabled(context, true)) {
            is GlyphTorchController.SetResult.Ok -> {
                running = true
                lastError = null
            }
            is GlyphTorchController.SetResult.Fail -> {
                running = false
                lastError = r.reason
            }
        }
    }

    override fun stop() {
        GlyphTorchController.setEnabled(context, false)
        running = false
        lastError = null
    }

    override fun getStatus(): TestStatus {
        if (lastError != null) return TestStatus.ERROR
        return if (running) TestStatus.RUNNING else TestStatus.IDLE
    }
}
