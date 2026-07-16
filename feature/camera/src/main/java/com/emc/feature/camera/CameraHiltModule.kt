package com.emc.feature.camera

import com.emc.common.base.TestModule
import dagger.Binds
import dagger.Module
import dagger.hilt.InstallIn
import dagger.hilt.components.SingletonComponent
import dagger.multibindings.IntoMap
import dagger.multibindings.StringKey

@Module
@InstallIn(SingletonComponent::class)
abstract class CameraHiltModule {

    @Binds
    @IntoMap
    @StringKey("front_camera")
    abstract fun bindFrontCamera(module: FrontCameraModule): TestModule

    @Binds
    @IntoMap
    @StringKey("rear_camera")
    abstract fun bindRearCamera(module: RearCameraModule): TestModule

    @Binds
    @IntoMap
    @StringKey("wide_preview")
    abstract fun bindWidePreview(module: WideAnglePreviewModule): TestModule

    @Binds
    @IntoMap
    @StringKey("tele_preview")
    abstract fun bindTelePreview(module: TelephotoPreviewModule): TestModule
}
