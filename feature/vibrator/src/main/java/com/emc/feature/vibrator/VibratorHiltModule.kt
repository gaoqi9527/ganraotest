package com.emc.feature.vibrator

import com.emc.common.base.TestModule
import dagger.Binds
import dagger.Module
import dagger.hilt.InstallIn
import dagger.hilt.components.SingletonComponent
import dagger.multibindings.IntoMap
import dagger.multibindings.StringKey

@Module
@InstallIn(SingletonComponent::class)
abstract class VibratorHiltModule {
    @Binds @IntoMap @StringKey("vibrator")
    abstract fun bind(module: VibratorTestModule): TestModule
}
