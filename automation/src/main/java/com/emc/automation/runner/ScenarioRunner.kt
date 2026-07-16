package com.emc.automation.runner

import com.emc.automation.scenario.ScenarioStep
import com.emc.common.logger.EmcLogger
import com.emc.domain.model.ScenarioConfig
import com.emc.domain.repository.TestRepository
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import javax.inject.Inject
import javax.inject.Singleton

data class ScenarioState(
    val running: Boolean = false,
    val currentModuleName: String = "",
    val currentStepIndex: Int = 0,
    val totalSteps: Int = 0,
    val loopCount: Int = 0
)

@Singleton
class ScenarioRunner @Inject constructor(
    private val repository: TestRepository,
    private val logger: EmcLogger
) {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private var job: Job? = null
    private var loopCount = 0

    private val _state = MutableStateFlow(ScenarioState())
    val state: StateFlow<ScenarioState> = _state.asStateFlow()

    private suspend fun runCycle(steps: List<ScenarioStep>) {
        loopCount++
        _state.value = _state.value.copy(
            running = true,
            loopCount = loopCount,
            totalSteps = steps.size
        )
        steps.forEachIndexed { index, step ->
            if (!currentCoroutineContext().isActive) return
            _state.value = _state.value.copy(
                currentModuleName = step.module.name,
                currentStepIndex = index + 1
            )
            try {
                repository.stopAll()
                step.module.start()
                logger.log(step.module.name, "SCENARIO_START", "duration=${step.durationMs}ms")
                delay(step.durationMs)
                step.module.stop()
                logger.log(step.module.name, "SCENARIO_END", "step completed")
            } catch (e: CancellationException) {
                step.module.stop()
                throw e
            } catch (e: Exception) {
                step.module.stop()
                logger.log(step.module.name, "ERROR", e.message ?: "")
            }
            // 步间间隔，给摄像头 Activity 等资源释放留时间
            if (currentCoroutineContext().isActive) {
                delay(STEP_INTERVAL_MS)
            }
        }
    }

    fun startScenario(config: ScenarioConfig) {
        stopScenario()
        loopCount = 0
        val steps = config.steps.mapNotNull { stepConfig ->
            repository.getModule(stepConfig.moduleId)?.let { module ->
                ScenarioStep(module, stepConfig.durationMs)
            }
        }
        if (steps.isEmpty()) return
        job = scope.launch {
            try {
                if (config.loop) {
                    while (isActive) {
                        runCycle(steps)
                    }
                } else {
                    runCycle(steps)
                }
            } finally {
                repository.stopAll()
                _state.value = ScenarioState()
            }
        }
    }

    fun stopScenario() {
        job?.cancel()
        job = null
        repository.stopAll()
        _state.value = ScenarioState()
    }

    fun isRunning(): Boolean = job?.isActive == true

    companion object {
        /** 场景步之间的冷却间隔 */
        private const val STEP_INTERVAL_MS = 2_000L
    }
}
