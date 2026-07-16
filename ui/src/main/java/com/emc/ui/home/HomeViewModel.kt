package com.emc.ui.home

import android.content.Context
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.emc.automation.runner.ScenarioRunner
import com.emc.automation.runner.ScenarioState
import com.emc.common.base.TestStatus
import com.emc.domain.model.MonitorData
import com.emc.domain.model.TestModuleInfo
import com.emc.common.utils.GlyphTorchController
import com.emc.domain.repository.TestRepository
import com.emc.domain.usecase.GetDefaultScenarioUseCase
import dagger.hilt.android.lifecycle.HiltViewModel
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import javax.inject.Inject

data class HomeUiState(
    val modules: List<TestModuleInfo> = emptyList(),
    val monitor: MonitorData = MonitorData(),
    val scenarioState: ScenarioState = ScenarioState(),
    val activeModuleId: String? = null,
    val glyphSetupHint: String? = null
)

@HiltViewModel
class HomeViewModel @Inject constructor(
    @ApplicationContext private val appContext: Context,
    private val repository: TestRepository,
    private val scenarioRunner: ScenarioRunner,
    private val getDefaultScenario: GetDefaultScenarioUseCase
) : ViewModel() {
    private val moduleOrder = listOf(
        "screen_on",
        "screen_off",
        "cpu_stress",
        "music",
        "front_camera",
        "rear_camera",
        "wide_preview",
        "tele_preview",
        "flashlight",
        "glyph_torch",
        "vibrator"
    )

    private val _uiState = MutableStateFlow(HomeUiState())
    val uiState: StateFlow<HomeUiState> = _uiState.asStateFlow()

    init {
        refreshModules()
        viewModelScope.launch {
            repository.observeMonitorData().collect { data ->
                _uiState.update { it.copy(monitor = data) }
            }
        }
        viewModelScope.launch {
            scenarioRunner.state.collect { state ->
                _uiState.update { it.copy(scenarioState = state) }
            }
        }
        viewModelScope.launch {
            while (isActive) {
                refreshModules()
                delay(500)
            }
        }
    }

    fun refreshModules() {
        val all = repository.getAllModuleInfo()
        val visible = all.filter { it.id in moduleOrder }
        val sorted = visible.sortedWith(
            compareBy<TestModuleInfo> { module ->
                val idx = moduleOrder.indexOf(module.id)
                if (idx >= 0) idx else Int.MAX_VALUE
            }.thenBy { it.name }
        )
        _uiState.update {
            it.copy(
                modules = sorted,
                glyphSetupHint = GlyphTorchController.setupHint(appContext)
            )
        }
    }

    fun toggleModule(moduleId: String) {
        val status = repository.getModuleStatus(moduleId)
        if (status == TestStatus.RUNNING) {
            repository.stopModule(moduleId)
            _uiState.update { it.copy(activeModuleId = null) }
        } else {
            scenarioRunner.stopScenario()
            repository.startModule(moduleId)
            _uiState.update { it.copy(activeModuleId = moduleId) }
        }
        refreshModules()
    }

    fun startAutoScenario() {
        repository.stopAll()
        scenarioRunner.startScenario(getDefaultScenario())
        refreshModules()
    }

    fun stopAll() {
        scenarioRunner.stopScenario()
        repository.stopAll()
        _uiState.update { it.copy(activeModuleId = null) }
        refreshModules()
    }

    fun formatRunningTime(ms: Long): String {
        val totalSec = ms / 1000
        val h = totalSec / 3600
        val m = (totalSec % 3600) / 60
        val s = totalSec % 60
        return "%02d:%02d:%02d".format(h, m, s)
    }
}
