package com.emc.feature.gps

import com.emc.common.base.TestModule
import dagger.Binds
import dagger.Module
import dagger.hilt.InstallIn
import dagger.hilt.components.SingletonComponent
import dagger.multibindings.IntoMap
import dagger.multibindings.StringKey

@Module
@InstallIn(SingletonComponent::class)
abstract class GpsHiltModule {
    @Binds @IntoMap @StringKey("gps")
    abstract fun bind(module: GpsTestModule): TestModule
}
