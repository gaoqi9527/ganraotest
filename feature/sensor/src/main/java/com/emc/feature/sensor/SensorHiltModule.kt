package com.emc.feature.sensor

import com.emc.common.base.TestModule
import dagger.Binds
import dagger.Module
import dagger.hilt.InstallIn
import dagger.hilt.components.SingletonComponent
import dagger.multibindings.IntoMap
import dagger.multibindings.StringKey

@Module
@InstallIn(SingletonComponent::class)
abstract class SensorHiltModule {
    @Binds @IntoMap @StringKey("sensor")
    abstract fun bind(module: SensorMonitorTestModule): TestModule
}
