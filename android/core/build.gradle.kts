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
    implementation(project(":api"))
    testImplementation(libs.junit)
}
