package com.emc.domain.model

import com.emc.common.base.TestStatus

data class TestModuleInfo(
    val id: String,
    val name: String,
    val status: TestStatus
)

data class MonitorData(
    val cpuTemperature: Float = 0f,
    val batteryTemperature: Float = 0f,
    val currentMa: Int = 0,
    val batteryLevel: Int = 0,
    val cpuUsage: Float = 0f,
    val memoryUsage: Float = 0f,
    val runningTimeMs: Long = 0L
)

data class ScenarioConfig(
    val name: String,
    val steps: List<ScenarioStepConfig>,
    val loop: Boolean = true
)

data class ScenarioStepConfig(
    val moduleId: String,
    val durationMs: Long
)
