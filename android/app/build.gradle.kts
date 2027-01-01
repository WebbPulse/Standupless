import com.android.build.api.dsl.ApplicationProductFlavor
import groovy.json.JsonSlurper

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
}

/**
 * Points a flavor at one hosted environment.
 *
 * @param appName the name under the launcher icon.
 * @param appHost the host that serves the web app and its links.
 * @param urlScheme the custom scheme the sign-in return arrives on.
 */
fun ApplicationProductFlavor.targetEnvironment(
    appName: String,
    appHost: String,
    urlScheme: String,
) {
    resValue("string", "app_name", appName)
    buildConfigField("String", "APP_HOST", "\"$appHost\"")
    buildConfigField("String", "URL_SCHEME", "\"$urlScheme\"")
    buildConfigField("String", "API_BASE_URL", "\"https://api.$appHost\"")
    manifestPlaceholders["appHost"] = appHost
    manifestPlaceholders["urlScheme"] = urlScheme
}

val mobilePackageVersion: Provider<String> =
    providers
        .fileContents(rootProject.layout.projectDirectory.file("../mobile/package.json"))
        .asText
        .map { text -> (JsonSlurper().parseText(text) as Map<*, *>)["version"].toString() }

val releaseKeystore: String? =
    providers.environmentVariable("STANDUPLESS_ANDROID_KEYSTORE_PATH").orNull

val robolectricAndroid: Configuration =
    configurations.create("robolectricAndroid") {
        isCanBeConsumed = false
        isTransitive = false
    }

val syncRobolectricAndroid: TaskProvider<Sync> =
    tasks.register<Sync>("syncRobolectricAndroid") {
        from(robolectricAndroid)
        into(layout.buildDirectory.dir("robolectric-android"))
    }

android {
    namespace = "dev.standupless.app"

    defaultConfig {
        applicationId = "dev.standupless.app"
        targetSdk = 37
        versionCode =
            providers
                .environmentVariable("STANDUPLESS_ANDROID_VERSION_CODE")
                .orElse("1")
                .get()
                .toInt()
        versionName =
            providers
                .environmentVariable("STANDUPLESS_ANDROID_VERSION_NAME")
                .orElse(mobilePackageVersion)
                .get()
    }

    signingConfigs {
        if (releaseKeystore != null) {
            create("release") {
                storeFile = file(releaseKeystore)
                storePassword =
                    providers.environmentVariable("STANDUPLESS_ANDROID_KEYSTORE_PASSWORD").orNull
                keyAlias = providers.environmentVariable("STANDUPLESS_ANDROID_KEY_ALIAS").orNull
                keyPassword =
                    providers.environmentVariable("STANDUPLESS_ANDROID_KEY_PASSWORD").orNull
            }
        }
    }

    buildTypes {
        release {
            signingConfig = signingConfigs.findByName("release")
        }
    }

    flavorDimensions += "environment"
    productFlavors {
        create("production") {
            isDefault = true
            targetEnvironment(
                appName = "Standupless",
                appHost = "standupless.dev",
                urlScheme = "standupless",
            )
        }
        create("staging") {
            applicationIdSuffix = ".staging"
            targetEnvironment(
                appName = "Standupless Staging",
                appHost = "staging.standupless.dev",
                urlScheme = "standupless-staging",
            )
        }
    }

    buildFeatures {
        buildConfig = true
        compose = true
        resValues = true
    }

    testOptions {
        unitTests {
            isIncludeAndroidResources = true
            all { test ->
                test.dependsOn(syncRobolectricAndroid)
                test.systemProperty("robolectric.offline", "true")
                test.systemProperty(
                    "robolectric.dependency.dir",
                    layout.buildDirectory
                        .dir("robolectric-android")
                        .get()
                        .asFile.path,
                )
                test.testLogging {
                    events("passed", "skipped", "failed")
                }
            }
        }
    }
}

dependencies {
    implementation(project(":core"))
    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.compose.material3)
    testImplementation(platform(libs.androidx.compose.bom))
    testImplementation(libs.androidx.compose.ui.test.junit4)
    testImplementation(libs.junit)
    testImplementation(libs.robolectric)
    robolectricAndroid(libs.robolectric.android)
}
