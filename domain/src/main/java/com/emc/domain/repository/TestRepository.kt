package com.emc.domain.repository

import com.emc.common.base.TestModule
import com.emc.common.base.TestStatus
import com.emc.domain.model.MonitorData
import com.emc.domain.model.TestModuleInfo
import kotlinx.coroutines.flow.Flow

interface TestRepository {
    fun getAllModules(): List<TestModule>
    fun getModule(id: String): TestModule?
    fun getAllModuleInfo(): List<TestModuleInfo>
    fun startModule(id: String)
    fun stopModule(id: String)
    fun stopAll()
    fun getModuleStatus(id: String): TestStatus
    fun observeMonitorData(): Flow<MonitorData>
}
