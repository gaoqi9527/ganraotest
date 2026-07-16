package com.emc.data.di

import com.emc.common.base.TestModule
import com.emc.data.repository.TestRepositoryImpl
import com.emc.domain.repository.TestRepository
import dagger.Binds
import dagger.Module
import dagger.hilt.InstallIn
import dagger.hilt.components.SingletonComponent
import dagger.multibindings.IntoMap
import dagger.multibindings.StringKey
import javax.inject.Singleton

@Module
@InstallIn(SingletonComponent::class)
abstract class RepositoryModule {

    @Binds
    @Singleton
    abstract fun bindTestRepository(impl: TestRepositoryImpl): TestRepository
}

/**
 * 测试模块注册表。
 * 新增 TestModule 时只需在此添加 @IntoMap 绑定。
 */
@Module
@InstallIn(SingletonComponent::class)
interface TestModuleRegistry
