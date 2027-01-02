package dev.standupless.app.design

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.Typography
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.ProvidableCompositionLocal
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

/** The product's colors in the theme that is on. */
internal val LocalPalette: ProvidableCompositionLocal<Palette> =
    staticCompositionLocalOf { lightPalette }

private val largest: TextStyle = textStyle(22, 28, FontWeight.SemiBold)
private val title: TextStyle = textStyle(18, 24, FontWeight.SemiBold)

private val typography: Typography =
    Typography(
        displayLarge = largest,
        displayMedium = largest,
        displaySmall = largest,
        headlineLarge = largest,
        headlineMedium = largest,
        headlineSmall = largest,
        titleLarge = title,
        titleMedium = textStyle(15, 22, FontWeight.SemiBold),
        titleSmall = textStyle(13, 20, FontWeight.SemiBold),
        bodyLarge = textStyle(15, 22),
        bodyMedium = textStyle(14, 20),
        bodySmall = textStyle(13, 20),
        labelLarge = textStyle(14, 20, FontWeight.Medium),
        labelMedium = textStyle(12, 16, FontWeight.Medium),
        labelSmall = textStyle(11, 16, FontWeight.Medium),
    )

private val shapes: Shapes =
    Shapes(
        extraSmall = RoundedCornerShape(4.dp),
        small = RoundedCornerShape(6.dp),
        medium = RoundedCornerShape(8.dp),
        large = RoundedCornerShape(12.dp),
        extraLarge = RoundedCornerShape(12.dp),
    )

/**
 * Gives the app the product's colors, type and shapes, in the device's light or dark theme.
 *
 * @param content the app.
 */
@Composable
internal fun StanduplessTheme(content: @Composable () -> Unit) {
    val isDark = isSystemInDarkTheme()
    val palette = if (isDark) darkPalette else lightPalette
    CompositionLocalProvider(LocalPalette provides palette) {
        MaterialTheme(
            colorScheme = palette.toColorScheme(isDark),
            shapes = shapes,
            typography = typography,
            content = content,
        )
    }
}

/**
 * Creates a text style that grows with the device's text size.
 *
 * @param size the size of the letters.
 * @param lineHeight the height of a line.
 * @param weight how bold it is.
 * @return the style.
 */
private fun textStyle(
    size: Int,
    lineHeight: Int,
    weight: FontWeight = FontWeight.Normal,
): TextStyle = TextStyle(fontSize = size.sp, lineHeight = lineHeight.sp, fontWeight = weight)
