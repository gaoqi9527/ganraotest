package com.emc.automation.adb



import android.content.BroadcastReceiver

import android.content.Context

import android.content.Intent

import com.emc.automation.runner.ScenarioRunner

import com.emc.domain.repository.TestRepository

import com.emc.domain.usecase.GetDefaultScenarioUseCase

import dagger.hilt.android.AndroidEntryPoint

import javax.inject.Inject



/**

 * ADB 远程控制接口（与 Desense 自动化平台将来调用方式一致）。

 *

 * 启动单项测试:

 *   adb shell am broadcast -a com.emc.test.START --es module cpu_stress

 *

 * 停止所有测试:

 *   adb shell am broadcast -a com.emc.test.STOP

 *

 * 启动 APK 稳定性老化（10 模块短周期轮换）:

 *   adb shell am broadcast -a com.emc.test.SCENARIO

 *

 * 灭屏 (手动 Desense 时使用，不参与老化):

 *   adb shell input keyevent 26

 */

@AndroidEntryPoint

class AdbControlReceiver : BroadcastReceiver() {



    @Inject lateinit var repository: TestRepository

    @Inject lateinit var scenarioRunner: ScenarioRunner

    @Inject lateinit var getDefaultScenario: GetDefaultScenarioUseCase



    override fun onReceive(context: Context, intent: Intent) {

        when (intent.action) {

            ACTION_START -> {

                val moduleId = intent.getStringExtra(EXTRA_MODULE) ?: return

                scenarioRunner.stopScenario()

                repository.startModule(moduleId)

            }

            ACTION_STOP -> {

                scenarioRunner.stopScenario()

                repository.stopAll()

            }

            ACTION_SCENARIO -> {

                scenarioRunner.startScenario(getDefaultScenario())

            }

        }

    }



    companion object {

        const val ACTION_START = "com.emc.test.START"

        const val ACTION_STOP = "com.emc.test.STOP"

        const val ACTION_SCENARIO = "com.emc.test.SCENARIO"

        const val EXTRA_MODULE = "module"

    }

}

