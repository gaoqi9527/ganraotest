package com.emc.automation.scenario

import com.emc.common.base.TestModule

data class ScenarioStep(
    val module: TestModule,
    val durationMs: Long
)
