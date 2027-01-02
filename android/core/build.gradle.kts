plugins {
    alias(libs.plugins.android.library)
}

android {
    namespace = "dev.standupless.core"
}

kotlin {
    explicitApi()
}

dependencies {
    api(project(":api"))
    api(libs.kotlinx.coroutines.core)
    testImplementation(libs.junit)
}
