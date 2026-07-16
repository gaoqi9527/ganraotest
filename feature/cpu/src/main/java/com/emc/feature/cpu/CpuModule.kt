package com.emc.feature.cpu

import com.emc.common.base.TestModule
import dagger.Binds
import dagger.Module
import dagger.hilt.InstallIn
import dagger.hilt.components.SingletonComponent
import dagger.multibindings.IntoMap
import dagger.multibindings.StringKey

@Module
@InstallIn(SingletonComponent::class)
abstract class CpuModule {

    @Binds
    @IntoMap
    @StringKey("cpu_stress")
    abstract fun bindCpuStress(module: CpuStressModule): TestModule
}
