package com.emc.feature.flashlight

import com.emc.common.base.TestModule
import dagger.Binds
import dagger.Module
import dagger.hilt.InstallIn
import dagger.hilt.components.SingletonComponent
import dagger.multibindings.IntoMap
import dagger.multibindings.StringKey

@Module
@InstallIn(SingletonComponent::class)
abstract class FlashlightHiltModule {

    @Binds
    @IntoMap
    @StringKey("flashlight")
    abstract fun bindFlashlight(module: FlashlightModule): TestModule

    @Binds
    @IntoMap
    @StringKey("glyph_torch")
    abstract fun bindGlyphTorch(module: GlyphTorchModule): TestModule
}
