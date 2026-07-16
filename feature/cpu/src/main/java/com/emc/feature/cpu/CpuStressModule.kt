package com.emc.feature.cpu

import com.emc.common.base.TestModule
import com.emc.common.base.TestStatus
import javax.inject.Inject
import javax.inject.Singleton

@Singleton
class CpuStressModule @Inject constructor() : TestModule {

    override val id = "cpu_stress"
    override val name = "CPU 满载"

    @Volatile
    private var running = false
    private val threads = mutableListOf<Thread>()

    override fun start() {
        if (running) return
        running = true
        threads.clear()
        repeat(Runtime.getRuntime().availableProcessors()) {
            val thread = Thread {
                while (running) {
                    kotlin.math.sqrt(Math.random())
                }
            }
            thread.start()
            threads.add(thread)
        }
    }

    override fun stop() {
        running = false
        threads.forEach { it.interrupt() }
        threads.clear()
    }

    override fun getStatus(): TestStatus {
        return if (running) TestStatus.RUNNING else TestStatus.IDLE
    }
}
