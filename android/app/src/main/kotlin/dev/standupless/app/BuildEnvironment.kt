package dev.standupless.app

import dev.standupless.core.environment.AppEnvironment
import dev.standupless.core.environment.EnvironmentName

/** The environment this build's product flavor targets. */
internal val buildEnvironment: AppEnvironment =
    AppEnvironment(
        name = EnvironmentName.fromId(BuildConfig.FLAVOR),
        appHost = BuildConfig.APP_HOST,
        urlScheme = BuildConfig.URL_SCHEME,
        apiBaseUrl = BuildConfig.API_BASE_URL,
    )
