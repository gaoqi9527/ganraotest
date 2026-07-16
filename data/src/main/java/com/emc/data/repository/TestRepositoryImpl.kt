package com.emc.data.repository

import android.content.Context
import com.emc.common.base.TestModule
import com.emc.common.base.TestStatus
import com.emc.common.logger.EmcLogger
import com.emc.common.utils.SystemMonitor
import com.emc.common.utils.GlyphTorchController
import com.emc.domain.model.MonitorData
import com.emc.domain.model.TestModuleInfo
import com.emc.domain.repository.TestRepository
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import javax.inject.Inject
import javax.inject.Singleton

@Singleton
class TestRepositoryImpl @Inject constructor(
    @ApplicationContext private val context: Context,
    private val modules: Map<String, @JvmSuppressWildcards TestModule>
) : TestRepository {

    private val allModules: Map<String, TestModule> = buildMap {
        putAll(modules)
        if (!containsKey(GLYPH_TORCH_ID)) {
            // 兜底注入，避免模块绑定异常时 UI 丢失“灯带常亮”按钮
            put(GLYPH_TORCH_ID, DirectGlyphTorchModule(context))
        }
    }

    private val logger = EmcLogger.getInstance(context)
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private val startTimeMs = System.currentTimeMillis()
    private var activeModuleId: String? = null

    override fun getAllModules(): List<TestModule> = allModules.values.toList()

    override fun getModule(id: String): TestModule? = allModules[id]

    override fun getAllModuleInfo(): List<TestModuleInfo> {
        return allModules.map { (id, module) ->
            TestModuleInfo(id, module.name, module.getStatus())
        }
    }

    override fun startModule(id: String) {
        val module = allModules[id] ?: return
        stopAllExcept(id)
        try {
            module.start()
            activeModuleId = id
            logger.log(module.name, "RUNNING", "测试启动")
        } catch (e: Exception) {
            logger.log(module.name, "ERROR", e.message ?: "未知错误")
        }
    }

    override fun stopModule(id: String) {
        val module = allModules[id] ?: return
        try {
            module.stop()
            logger.log(module.name, "IDLE", "测试停止")
            if (activeModuleId == id) activeModuleId = null
        } catch (e: Exception) {
            logger.log(module.name, "ERROR", e.message ?: "停止失败")
        }
    }

    override fun stopAll() {
        allModules.keys.forEach { stopModule(it) }
        activeModuleId = null
    }

    override fun getModuleStatus(id: String): TestStatus {
        return allModules[id]?.getStatus() ?: TestStatus.IDLE
    }

    override fun observeMonitorData(): Flow<MonitorData> = flow {
        while (true) {
            emit(
                MonitorData(
                    cpuTemperature = SystemMonitor.getCpuTemperature(),
                    batteryTemperature = SystemMonitor.getBatteryTemperature(context),
                    currentMa = SystemMonitor.getCurrentMa(context),
                    batteryLevel = SystemMonitor.getBatteryLevel(context),
                    cpuUsage = SystemMonitor.getCpuUsagePercent(),
                    memoryUsage = SystemMonitor.getMemoryUsagePercent(context),
                    runningTimeMs = System.currentTimeMillis() - startTimeMs
                )
            )
            delay(2000)
        }
    }

    private fun stopAllExcept(exceptId: String) {
        allModules.keys.filter { it != exceptId }.forEach { stopModule(it) }
    }

    init {
        scope.launch {
            observeMonitorData().collect { data ->
                activeModuleId?.let { id ->
                    allModules[id]?.let { module ->
                        if (module.getStatus() == TestStatus.RUNNING) {
                            logger.log(
                                module.name,
                                "RUNNING",
                                "cpu=${"%.1f".format(data.cpuUsage)}% temp=${"%.1f".format(data.cpuTemperature)}"
                            )
                        }
                    }
                }
            }
        }
    }

    private class DirectGlyphTorchModule(
        private val context: Context
    ) : TestModule {
        override val id: String = GLYPH_TORCH_ID
        override val name: String = "灯带常亮"
        @Volatile
        private var running: Boolean = false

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

    companion object {
        private const val GLYPH_TORCH_ID = "glyph_torch"
    }
}
