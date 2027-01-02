import com.android.build.api.dsl.CommonExtension
import org.jetbrains.kotlin.gradle.tasks.KotlinCompilationTask
import org.jlleitschuh.gradle.ktlint.KtlintExtension

plugins {
    alias(libs.plugins.android.application) apply false
    alias(libs.plugins.android.library) apply false
    alias(libs.plugins.kotlin.compose) apply false
    alias(libs.plugins.kotlin.jvm) apply false
    alias(libs.plugins.kotlin.serialization) apply false
    alias(libs.plugins.ktlint)
}

val ktlintVersion: String = libs.versions.ktlint.get()

allprojects {
    apply(plugin = "org.jlleitschuh.gradle.ktlint")

    val buildOutput: File = layout.buildDirectory.get().asFile

    extensions.configure<KtlintExtension> {
        version = ktlintVersion
        filter {
            exclude { element -> element.file.startsWith(buildOutput) }
        }
    }
}

subprojects {
    pluginManager.withPlugin("com.android.base") {
        extensions.configure<CommonExtension> {
            compileSdk = 37
            compileSdkMinor = 1
            defaultConfig.minSdk = 26
            compileOptions.sourceCompatibility = JavaVersion.VERSION_21
            compileOptions.targetCompatibility = JavaVersion.VERSION_21
            lint.apply {
                warningsAsErrors = true
                abortOnError = true
                checkTestSources = true
                disable +=
                    setOf(
                        "AndroidGradlePluginVersion",
                        "GradleDependency",
                        "NewerVersionAvailable",
                        "OldTargetApi",
                    )
            }
        }
    }

    tasks.withType<KotlinCompilationTask<*>>().configureEach {
        compilerOptions.allWarningsAsErrors = true
    }

    tasks.withType<Test>().configureEach {
        testLogging {
            events("passed", "skipped", "failed")
        }
    }
}
