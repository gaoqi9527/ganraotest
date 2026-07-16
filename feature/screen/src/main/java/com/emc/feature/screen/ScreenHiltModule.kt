package com.emc.feature.screen

import com.emc.common.base.TestModule
import dagger.Binds
import dagger.Module
import dagger.hilt.InstallIn
import dagger.hilt.components.SingletonComponent
import dagger.multibindings.IntoMap
import dagger.multibindings.StringKey

@Module
@InstallIn(SingletonComponent::class)
abstract class ScreenModule {

    @Binds
    @IntoMap
    @StringKey("screen_on")
    abstract fun bindScreenOn(module: ScreenOnModule): TestModule

    @Binds
    @IntoMap
    @StringKey("screen_off")
    abstract fun bindScreenOff(module: ScreenOffModule): TestModule
}
