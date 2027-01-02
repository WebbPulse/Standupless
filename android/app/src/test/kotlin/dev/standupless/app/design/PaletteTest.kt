package dev.standupless.app.design

import androidx.compose.material3.ColorScheme
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.luminance
import androidx.compose.ui.graphics.toArgb
import dev.standupless.app.R
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

private const val READABLE: Float = 4.5f

/** Tests for the colors of both themes. */
@RunWith(RobolectricTestRunner::class)
class PaletteTest {
    /** Every text can be read on the background that it is used on. */
    @Test
    fun keepsTextReadable() {
        mapOf("light" to lightPalette, "dark" to darkPalette).forEach { (name, palette) ->
            val colors = palette.toColorScheme(isDark = palette == darkPalette)
            val backgrounds = listOf(palette.bg, palette.surface, palette.overlay)
            val texts =
                listOf(palette.text, palette.textMuted, palette.accent, palette.danger)
            val pairs =
                backgrounds.flatMap { background -> texts.map { text -> text to background } } +
                    colors.textsOnTheirBackgrounds()
            pairs.forEach { (text, background) ->
                val contrast = contrast(text, background)
                assertTrue("$name: $text on $background is $contrast", contrast >= READABLE)
            }
        }
    }

    /** The window has the screens' background before the first screen is drawn. */
    @Test
    fun startsWithTheRightBackground() {
        assertEquals(lightPalette.bg.toArgb(), windowBackground())
    }

    /** The same holds in the dark theme. */
    @Test
    @Config(qualifiers = "night")
    fun startsDarkInTheDarkTheme() {
        assertEquals(darkPalette.bg.toArgb(), windowBackground())
    }

    /**
     * Reads the color that Android draws before the app does.
     *
     * @return the color.
     */
    private fun windowBackground(): Int =
        RuntimeEnvironment.getApplication().getColor(R.color.window_background)

    /**
     * Lists the texts that Material's components draw.
     *
     * @return each text's color with its background.
     */
    private fun ColorScheme.textsOnTheirBackgrounds(): List<Pair<Color, Color>> = listOf(
        onPrimary to primary,
        onPrimaryContainer to primaryContainer,
        onSecondary to secondary,
        onSecondaryContainer to secondaryContainer,
        onTertiary to tertiary,
        onTertiaryContainer to tertiaryContainer,
        onSurface to errorContainer,
        primary to errorContainer,
        onError to error,
        inverseOnSurface to inverseSurface,
    )

    /**
     * Measures how well two colors can be told apart, as WCAG does.
     *
     * @param first one color.
     * @param second the other one.
     * @return the contrast, from 1 to 21.
     */
    private fun contrast(first: Color, second: Color): Float {
        val (dark, light) = listOf(first.luminance(), second.luminance()).sorted()
        return (light + 0.05f) / (dark + 0.05f)
    }
}
