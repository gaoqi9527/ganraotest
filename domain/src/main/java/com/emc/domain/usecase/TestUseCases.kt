package com.emc.domain.usecase



import com.emc.domain.model.ScenarioConfig

import com.emc.domain.model.ScenarioStepConfig

import javax.inject.Inject



/**

 * APK 稳定性老化场景：短周期轮换全部可自动化模块（不含灭屏），

 * 验证远程启停与场景切换在长时间运行下不崩溃、不卡死。

 */

class GetDefaultScenarioUseCase @Inject constructor() {

    operator fun invoke(): ScenarioConfig {

        return ScenarioConfig(

            name = "APK 稳定性老化",

            steps = AGING_MODULE_IDS.map { moduleId ->

                ScenarioStepConfig(moduleId, AGING_STEP_DURATION_MS)

            },

            loop = true

        )

    }



    companion object {

        /** 每步运行时长（秒级轮换，侧重切换频率而非硬件 soak） */

        private const val AGING_STEP_DURATION_MS = 45_000L



        /** 参与老化的模块，顺序与 Desense 平台预期切换顺序一致；不含 screen_off */

        val AGING_MODULE_IDS: List<String> = listOf(

            "screen_on",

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

    }

}

