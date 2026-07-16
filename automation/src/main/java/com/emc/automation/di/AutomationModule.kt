package com.emc.automation.di

import android.content.Context
import com.emc.common.logger.EmcLogger
import dagger.Module
import dagger.Provides
import dagger.hilt.InstallIn
import dagger.hilt.android.qualifiers.ApplicationContext
import dagger.hilt.components.SingletonComponent
import javax.inject.Singleton

@Module
@InstallIn(SingletonComponent::class)
object AutomationModule {

    @Provides
    @Singleton
    fun provideEmcLogger(@ApplicationContext context: Context): EmcLogger {
        return EmcLogger.getInstance(context)
    }
}
