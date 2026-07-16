package com.emc.common.base

/**
 * 所有 EMC 测试项的统一接口。
 * 新增测试场景只需实现此接口并注册到 DI 模块即可。
 */
interface TestModule {
    val id: String
    val name: String

    fun start()
    fun stop()
    fun getStatus(): TestStatus
}

enum class TestStatus {
    IDLE,
    RUNNING,
    ERROR,
    COMPLETED
}
