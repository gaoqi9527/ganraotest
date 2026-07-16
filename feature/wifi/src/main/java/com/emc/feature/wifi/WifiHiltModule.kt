package com.emc.feature.wifi

import com.emc.common.base.TestModule
import dagger.Binds
import dagger.Module
import dagger.hilt.InstallIn
import dagger.hilt.components.SingletonComponent
import dagger.multibindings.IntoMap
import dagger.multibindings.StringKey

@Module
@InstallIn(SingletonComponent::class)
abstract class WifiHiltModule {
    @Binds @IntoMap @StringKey("wifi_scan")
    abstract fun bind(module: WifiScanTestModule): TestModule
}
