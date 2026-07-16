package com.emc.testtool

import android.Manifest
import android.content.Intent
import android.graphics.Color
import android.os.Bundle
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsControllerCompat
import com.emc.common.permission.EmcPermissions
import com.emc.feature.camera.CameraActivityLauncher
import com.emc.feature.screen.ScreenKeepAliveService
import com.emc.ui.home.HomeScreen
import com.emc.ui.theme.EmcTheme
import dagger.hilt.android.AndroidEntryPoint
import javax.inject.Inject

@AndroidEntryPoint
class MainActivity : ComponentActivity() {

    @Inject lateinit var cameraActivityLauncher: CameraActivityLauncher

    private val permissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { /* 权限结果 */ }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        startScreenAwakeService()
        requestPermissionsIfNeeded()
        applySystemBarStyle()
        setContent {
            EmcTheme {
                HomeScreen()
            }
        }
    }

    override fun onDestroy() {
        stopScreenAwakeService()
        super.onDestroy()
    }

    override fun onStart() {
        super.onStart()
        cameraActivityLauncher.bind(this)
    }

    override fun onStop() {
        cameraActivityLauncher.unbind(this)
        super.onStop()
    }

    private fun applySystemBarStyle() {
        val barColor = Color.parseColor("#1A1C1E")
        WindowCompat.setDecorFitsSystemWindows(window, true)
        window.statusBarColor = barColor
        window.navigationBarColor = barColor
        WindowInsetsControllerCompat(window, window.decorView).apply {
            isAppearanceLightStatusBars = false
            isAppearanceLightNavigationBars = false
        }
    }

    private fun requestPermissionsIfNeeded() {
        val missing = EmcPermissions.getMissingPermissions(this)
        if (missing.isNotEmpty()) {
            permissionLauncher.launch(missing.toTypedArray())
        }
    }

    private fun startScreenAwakeService() {
        val intent = Intent(this, ScreenKeepAliveService::class.java)
        startForegroundService(intent)
    }

    private fun stopScreenAwakeService() {
        stopService(Intent(this, ScreenKeepAliveService::class.java))
    }
}
