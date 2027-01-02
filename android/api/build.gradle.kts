import javax.inject.Inject

plugins {
    alias(libs.plugins.android.library)
    alias(libs.plugins.kotlin.serialization)
}

/** Writes the Kotlin API client from the backend's OpenAPI schema. */
@CacheableTask
abstract class GenerateApiClient : DefaultTask() {
    /** The backend's OpenAPI schema. */
    @get:InputFile
    @get:PathSensitive(PathSensitivity.NONE)
    abstract val schema: RegularFileProperty

    /** The file with the operations that the iOS and Android apps use. */
    @get:InputFile
    @get:PathSensitive(PathSensitivity.NONE)
    abstract val allowlist: RegularFileProperty

    /** The generator and its libraries. */
    @get:Classpath
    abstract val generator: ConfigurableFileCollection

    /** Where the sources go. */
    @get:OutputDirectory
    abstract val outputDirectory: DirectoryProperty

    /** Starts the generator. */
    @get:Inject
    abstract val processes: ExecOperations

    /** Runs the generator. */
    @TaskAction
    fun generate() {
        processes.javaexec {
            mainClass = "dev.standupless.api.generator.MainKt"
            classpath = generator
            args(
                schema.get().asFile.path,
                allowlist.get().asFile.path,
                outputDirectory.get().asFile.path,
            )
        }
    }
}

val apiGenerator: Configuration =
    configurations.create("apiGenerator") {
        isCanBeConsumed = false
        attributes {
            attribute(Usage.USAGE_ATTRIBUTE, objects.named(Usage.JAVA_RUNTIME))
        }
    }

android {
    namespace = "dev.standupless.api"

    testOptions {
        unitTests.isReturnDefaultValues = true
    }
}

androidComponents {
    onVariants { variant ->
        val variantName = variant.name.replaceFirstChar(Char::uppercaseChar)
        val generateApiClient =
            tasks.register<GenerateApiClient>("generate${variantName}ApiClient") {
                val repository = rootProject.layout.projectDirectory.dir("..")
                schema = repository.file("backend/openapi.json")
                allowlist =
                    repository.file(
                        "ios/Packages/StanduplessAPI/Sources/StanduplessAPI/" +
                            "openapi-generator-config.yaml",
                    )
                generator.from(apiGenerator)
            }
        variant.sources.kotlin?.addGeneratedSourceDirectory(
            generateApiClient,
            GenerateApiClient::outputDirectory,
        )
    }
}

kotlin {
    explicitApi()
}

dependencies {
    apiGenerator(project(":api-generator"))
    api(libs.kotlinx.serialization.json)
    implementation(libs.kotlinx.coroutines.core)
    implementation(libs.okhttp)
    testImplementation(libs.junit)
    testImplementation(libs.mockwebserver)
}
