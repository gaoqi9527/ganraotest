import org.gradle.jvm.toolchain.JavaLanguageVersion

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.android)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.hilt)
    alias(libs.plugins.ksp)
}

android {
    namespace = "com.emc.testtool"
    compileSdk = 36

    defaultConfig {
        applicationId = "com.emc.testtool"
        minSdk = 33
        targetSdk = 36
        versionCode = 1
        versionName = "1.0.0"
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro"
            )
        }
    }

    buildFeatures {
        compose = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlin {
        jvmToolchain {
            languageVersion = JavaLanguageVersion.of(21)
        }
    }

    kotlinOptions {
        jvmTarget = "17"
    }
}

dependencies {
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.lifecycle.runtime.ktx)
    implementation(libs.androidx.activity.compose)
    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.compose.ui)
    implementation(libs.androidx.compose.material3)
    implementation(libs.hilt.android)
    ksp(libs.hilt.compiler)

    implementation(project(":ui"))
    implementation(project(":data"))
    implementation(project(":domain"))
    implementation(project(":automation"))
    implementation(project(":common:base"))
    implementation(project(":common:logger"))
    implementation(project(":common:utils"))
    implementation(project(":common:permission"))
    implementation(project(":feature:screen"))
    implementation(project(":feature:cpu"))
    implementation(project(":feature:audio"))
    implementation(project(":feature:camera"))
    implementation(project(":feature:flashlight"))
    implementation(project(":feature:wifi"))
    implementation(project(":feature:bluetooth"))
    implementation(project(":feature:gps"))
    implementation(project(":feature:vibrator"))
    implementation(project(":feature:sensor"))
    implementation(project(":feature:charging"))
}
