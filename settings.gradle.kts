pluginManagement {
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}

dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        mavenCentral()
    }
}

rootProject.name = "EMCTestTool"

include(":app")
include(":common:base")
include(":common:utils")
include(":common:logger")
include(":common:permission")
include(":domain")
include(":data")
include(":automation")
include(":ui")
include(":feature:screen")
include(":feature:cpu")
include(":feature:audio")
include(":feature:camera")
include(":feature:flashlight")
include(":feature:vibrator")
include(":feature:bluetooth")
include(":feature:wifi")
include(":feature:gps")
include(":feature:sensor")
include(":feature:charging")
