package com.emc.ui.home

import android.app.Activity
import android.content.Context
import android.content.ContextWrapper
import android.view.WindowManager
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.hilt.navigation.compose.hiltViewModel
import com.emc.common.base.TestStatus

@Composable
fun HomeScreen(
    viewModel: HomeViewModel = hiltViewModel()
) {
    val uiState by viewModel.uiState.collectAsState()
    val view = LocalView.current
    val isScreenOnRunning = uiState.modules.any { it.id == "screen_on" && it.status == TestStatus.RUNNING }
    val visibleModuleIds = setOf(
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
    val visibleModules = uiState.modules.filter { it.id in visibleModuleIds }

    DisposableEffect(isScreenOnRunning) {
        val activity = view.context.findActivity()
        if (activity != null) {
            val window = activity.window
            if (isScreenOnRunning) {
                // 亮屏测试时强制窗口最大亮度并保持常亮
                window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                window.attributes = window.attributes.apply {
                    screenBrightness = 1.0f
                }
            } else {
                // 停止测试后恢复系统亮度策略
                window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                window.attributes = window.attributes.apply {
                    screenBrightness = WindowManager.LayoutParams.BRIGHTNESS_OVERRIDE_NONE
                }
            }
        }
        onDispose {
            if (isScreenOnRunning) {
                val activity = view.context.findActivity()
                activity?.window?.let { window ->
                    window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                    window.attributes = window.attributes.apply {
                        screenBrightness = WindowManager.LayoutParams.BRIGHTNESS_OVERRIDE_NONE
                    }
                }
            }
        }
    }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(Color(0xFF101418))
    ) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .statusBarsPadding()
                .navigationBarsPadding()
                .padding(16.dp)
        ) {
        Text(
            text = "EMC TEST TOOL",
            fontSize = 24.sp,
            fontWeight = FontWeight.Bold,
            color = MaterialTheme.colorScheme.primary
        )
        Text(
            text = "v1.0 | Android 13/14",
            fontSize = 12.sp,
            color = MaterialTheme.colorScheme.onSurfaceVariant
        )

        uiState.glyphSetupHint?.let { hint ->
            Spacer(modifier = Modifier.height(8.dp))
            Card(
                modifier = Modifier.fillMaxWidth(),
                colors = CardDefaults.cardColors(containerColor = Color(0xFF3A2A14))
            ) {
                Text(
                    text = hint,
                    modifier = Modifier.padding(10.dp),
                    fontSize = 11.sp,
                    color = Color(0xFFFFE082),
                    lineHeight = 15.sp
                )
            }
        }

        Spacer(modifier = Modifier.height(16.dp))

        MonitorPanel(
            cpuTemp = uiState.monitor.cpuTemperature,
            batteryTemp = uiState.monitor.batteryTemperature,
            currentMa = uiState.monitor.currentMa,
            batteryLevel = uiState.monitor.batteryLevel,
            cpuUsage = uiState.monitor.cpuUsage,
            runningTime = viewModel.formatRunningTime(uiState.monitor.runningTimeMs)
        )

        if (uiState.scenarioState.running) {
            Spacer(modifier = Modifier.height(8.dp))
            Text(
                text = "自动场景: ${uiState.scenarioState.currentModuleName} " +
                    "(${uiState.scenarioState.currentStepIndex}/${uiState.scenarioState.totalSteps}) " +
                    "循环 #${uiState.scenarioState.loopCount}",
                fontSize = 13.sp,
                color = MaterialTheme.colorScheme.tertiary
            )
        }

        Spacer(modifier = Modifier.height(16.dp))

        LazyVerticalGrid(
            columns = GridCells.Fixed(2),
            contentPadding = PaddingValues(4.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
            modifier = Modifier.weight(1f)
        ) {
            items(visibleModules) { module ->
                TestModuleButton(
                    name = module.name,
                    isRunning = module.status == TestStatus.RUNNING,
                    isError = module.status == TestStatus.ERROR,
                    onClick = { viewModel.toggleModule(module.id) }
                )
            }
        }

        Spacer(modifier = Modifier.height(12.dp))

        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            Button(
                onClick = { viewModel.startAutoScenario() },
                modifier = Modifier.weight(1f),
                enabled = !uiState.scenarioState.running
            ) {
                Text("自动循环")
            }
            OutlinedButton(
                onClick = { viewModel.stopAll() },
                modifier = Modifier.weight(1f)
            ) {
                Text("全部停止")
            }
        }
        }
    }
}

@Composable
private fun MonitorPanel(
    cpuTemp: Float,
    batteryTemp: Float,
    currentMa: Int,
    batteryLevel: Int,
    cpuUsage: Float,
    runningTime: String
) {
    Card(
        modifier = Modifier.fillMaxWidth(),
        colors = CardDefaults.cardColors(
            containerColor = MaterialTheme.colorScheme.surfaceVariant
        )
    ) {
        Column(modifier = Modifier.padding(12.dp)) {
            Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                Text("CPU 温度: ${"%.0f".format(cpuTemp)}℃")
                Text("电池温度: ${"%.0f".format(batteryTemp)}℃")
            }
            Spacer(modifier = Modifier.height(4.dp))
            Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                Text("电流: ${kotlin.math.abs(currentMa)}mA")
                Text("电量: $batteryLevel%")
            }
            Spacer(modifier = Modifier.height(4.dp))
            Text("CPU 占用: ${"%.1f".format(cpuUsage.coerceIn(0f, 100f))}%")
            Spacer(modifier = Modifier.height(4.dp))
            LinearProgressIndicator(
                progress = { (cpuUsage.coerceIn(0f, 100f)) / 100f },
                modifier = Modifier.fillMaxWidth()
            )
            Spacer(modifier = Modifier.height(4.dp))
            Text("运行时间: $runningTime", fontWeight = FontWeight.Medium)
        }
    }
}

@Composable
private fun TestModuleButton(
    name: String,
    isRunning: Boolean,
    isError: Boolean = false,
    onClick: () -> Unit
) {
    val bg = when {
        isError -> Color(0xFF8B3A3A)
        isRunning -> Color(0xFF2E7D32)
        else -> MaterialTheme.colorScheme.primary
    }
    val label = when {
        isError -> "! $name"
        isRunning -> "■ $name"
        else -> name
    }
    Button(
        onClick = onClick,
        modifier = Modifier
            .fillMaxWidth()
            .height(56.dp),
        colors = ButtonDefaults.buttonColors(containerColor = bg)
    ) {
        Text(text = label, fontSize = 14.sp)
    }
}

private tailrec fun Context.findActivity(): Activity? {
    return when (this) {
        is Activity -> this
        is ContextWrapper -> baseContext.findActivity()
        else -> null
    }
}
