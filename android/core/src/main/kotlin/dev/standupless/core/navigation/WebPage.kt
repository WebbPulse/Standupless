package dev.standupless.core.navigation

import java.net.URLEncoder

/** What a workspace has on the web only. */
public enum class WebPage(internal val path: String) {
    /** The initiatives. */
    INITIATIVES("initiatives"),

    /** The roadmap. */
    ROADMAP("roadmap"),

    /** The saved views, which include the dashboards. */
    VIEWS("views"),

    /** The settings, with the workspace's administration. */
    SETTINGS("settings"),
}

/**
 * Writes the address of one of a workspace's pages on the web.
 *
 * It tells the web app that an app opened the page, so that the page offers no purchases.
 *
 * @param appHost the web app's host.
 * @param slug the workspace's slug.
 * @param path the page's path in the workspace, one segment at a time.
 * @return the address.
 */
public fun webAddress(appHost: String, slug: String, vararg path: String): String {
    val segments =
        listOf("w", slug, *path).joinToString("/") { segment ->
            URLEncoder.encode(segment, "UTF-8").replace("+", "%20")
        }
    return "https://$appHost/$segments?in-app=1"
}

/**
 * Writes the address of a page that every workspace has.
 *
 * @param appHost the web app's host.
 * @param slug the workspace's slug.
 * @param page the page.
 * @return the address.
 */
public fun webAddress(appHost: String, slug: String, page: WebPage): String =
    webAddress(appHost, slug, page.path)
