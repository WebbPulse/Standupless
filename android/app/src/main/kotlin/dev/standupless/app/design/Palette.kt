package dev.standupless.app.design

import androidx.compose.material3.ColorScheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.ui.graphics.Color

/**
 * The product's colors, which have the same names and values as the web app's design tokens.
 *
 * Use the Material color roles where one fits.
 *
 * @property bg what screens are drawn on.
 * @property surface a slightly raised background.
 * @property raised a clearly raised background.
 * @property overlay the background of sheets and menus.
 * @property line the line between rows.
 * @property lineStrong the line around controls.
 * @property text ordinary text.
 * @property textMuted text that is less important.
 * @property textFaint hints.
 * @property accent the brand's color, for what can be tapped.
 * @property accentStrong accent-colored text on [accentSoft].
 * @property accentSoft the background of what is selected.
 * @property onAccent text on [accent].
 * @property danger failures and high urgency.
 * @property dangerSoft the background of failures.
 * @property warning warnings.
 * @property warningSoft the background of warnings.
 * @property success what is done.
 * @property successSoft the background of what is done.
 * @property merged merged pull requests.
 */
internal data class Palette(
    val bg: Color,
    val surface: Color,
    val raised: Color,
    val overlay: Color,
    val line: Color,
    val lineStrong: Color,
    val text: Color,
    val textMuted: Color,
    val textFaint: Color,
    val accent: Color,
    val accentStrong: Color,
    val accentSoft: Color,
    val onAccent: Color,
    val danger: Color,
    val dangerSoft: Color,
    val warning: Color,
    val warningSoft: Color,
    val success: Color,
    val successSoft: Color,
    val merged: Color,
)

/** The colors of the light theme. */
internal val lightPalette: Palette =
    Palette(
        bg = Color(0xFFFFFFFF),
        surface = Color(0xFFF7F7F8),
        raised = Color(0xFFEFEFF2),
        overlay = Color(0xFFFFFFFF),
        line = Color(0xFFE5E5EA),
        lineStrong = Color(0xFFCFD0D7),
        text = Color(0xFF1B1C20),
        textMuted = Color(0xFF62646F),
        textFaint = Color(0xFF686A74),
        accent = Color(0xFFB8451A),
        accentStrong = Color(0xFF97370F),
        accentSoft = Color(0xFFFBE9E0),
        onAccent = Color(0xFFFFFFFF),
        danger = Color(0xFFC42B33),
        dangerSoft = Color(0xFFFDECEC),
        warning = Color(0xFF8F5600),
        warningSoft = Color(0xFFFFF4E0),
        success = Color(0xFF177648),
        successSoft = Color(0xFFE3F6EC),
        merged = Color(0xFF7A45D6),
    )

/** The colors of the dark theme. */
internal val darkPalette: Palette =
    Palette(
        bg = Color(0xFF141518),
        surface = Color(0xFF1B1C20),
        raised = Color(0xFF232429),
        overlay = Color(0xFF26272C),
        line = Color(0xFF2A2B31),
        lineStrong = Color(0xFF3A3C44),
        text = Color(0xFFE7E7EB),
        textMuted = Color(0xFF9B9DA7),
        textFaint = Color(0xFF8A8D99),
        accent = Color(0xFFF2703A),
        accentStrong = Color(0xFFFF8A58),
        accentSoft = Color(0xFF3A231A),
        onAccent = Color(0xFF17120F),
        danger = Color(0xFFF0616A),
        dangerSoft = Color(0xFF3A2224),
        warning = Color(0xFFF2B134),
        warningSoft = Color(0xFF3A2F16),
        success = Color(0xFF4CC38A),
        successSoft = Color(0xFF17342A),
        merged = Color(0xFFA98BF5),
    )

/**
 * Gives every Material color role one of the product's colors.
 *
 * @param isDark whether these are the colors of the dark theme.
 * @return the colors for Material's components.
 */
internal fun Palette.toColorScheme(isDark: Boolean): ColorScheme =
    (if (isDark) darkColorScheme() else lightColorScheme()).copy(
        primary = accent,
        onPrimary = onAccent,
        primaryContainer = accentSoft,
        onPrimaryContainer = accentStrong,
        inversePrimary = accentSoft,
        secondary = textMuted,
        onSecondary = bg,
        secondaryContainer = accentSoft,
        onSecondaryContainer = accentStrong,
        tertiary = success,
        onTertiary = bg,
        tertiaryContainer = successSoft,
        onTertiaryContainer = success,
        background = bg,
        onBackground = text,
        surface = bg,
        onSurface = text,
        surfaceVariant = raised,
        onSurfaceVariant = textMuted,
        surfaceTint = accent,
        inverseSurface = text,
        inverseOnSurface = bg,
        error = danger,
        onError = bg,
        errorContainer = dangerSoft,
        onErrorContainer = danger,
        outline = lineStrong,
        outlineVariant = line,
        surfaceBright = bg,
        surfaceDim = surface,
        surfaceContainerLowest = bg,
        surfaceContainerLow = overlay,
        surfaceContainer = overlay,
        surfaceContainerHigh = overlay,
        surfaceContainerHighest = raised,
        primaryFixed = accentSoft,
        primaryFixedDim = accentSoft,
        onPrimaryFixed = accentStrong,
        onPrimaryFixedVariant = accentStrong,
        secondaryFixed = raised,
        secondaryFixedDim = raised,
        onSecondaryFixed = text,
        onSecondaryFixedVariant = textMuted,
        tertiaryFixed = successSoft,
        tertiaryFixedDim = successSoft,
        onTertiaryFixed = success,
        onTertiaryFixedVariant = success,
    )
