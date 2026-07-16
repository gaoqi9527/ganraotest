package com.emc.feature.charging

import com.emc.common.base.TestModule
import dagger.Binds
import dagger.Module
import dagger.hilt.InstallIn
import dagger.hilt.components.SingletonComponent
import dagger.multibindings.IntoMap
import dagger.multibindings.StringKey

@Module
@InstallIn(SingletonComponent::class)
abstract class ChargingHiltModule {
    @Binds @IntoMap @StringKey("charging")
    abstract fun bind(module: ChargingTestModule): TestModule
}
