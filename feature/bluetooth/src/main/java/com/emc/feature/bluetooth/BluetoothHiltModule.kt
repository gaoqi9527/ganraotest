package com.emc.feature.bluetooth

import com.emc.common.base.TestModule
import dagger.Binds
import dagger.Module
import dagger.hilt.InstallIn
import dagger.hilt.components.SingletonComponent
import dagger.multibindings.IntoMap
import dagger.multibindings.StringKey

@Module
@InstallIn(SingletonComponent::class)
abstract class BluetoothHiltModule {
    @Binds @IntoMap @StringKey("bluetooth_scan")
    abstract fun bind(module: BluetoothScanTestModule): TestModule
}
