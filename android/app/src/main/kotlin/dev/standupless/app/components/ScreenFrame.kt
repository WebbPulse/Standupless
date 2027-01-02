package dev.standupless.app.components

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.sizeIn
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import dev.standupless.app.R
import dev.standupless.app.navigation.Place
import dev.standupless.core.navigation.Screen
import dev.standupless.core.navigation.Workspace

/**
 * The frame of every screen in a workspace: a bar on top, and the screen's content below it.
 *
 * The first screen of a tab has the workspace menu in the bar, and every other one a way back. The
 * content is clear of the system bars and the keyboard already.
 *
 * @param place where the screen is.
 * @param title the screen's name.
 * @param modifier the modifier for the frame.
 * @param actions the buttons at the end of the bar, if any.
 * @param content the screen.
 */
@Composable
internal fun ScreenFrame(
    place: Place,
    title: String,
    modifier: Modifier = Modifier,
    actions: @Composable RowScope.() -> Unit = {},
    content: @Composable () -> Unit,
) {
    val isRoot = place.entry.screen is Screen.Root
    Column(modifier = modifier.fillMaxSize()) {
        TopBar(title, if (isRoot) place.workspace.name else null, actions) {
            if (isRoot) {
                WorkspaceButton(place.workspace, place.onOpenMenu)
            } else {
                IconButton(onClick = { place.model.navigator.back() }) {
                    Icon(painterResource(R.drawable.ic_back), stringResource(R.string.back))
                }
            }
        }
        Box(Modifier.weight(1f).fillMaxWidth()) { content() }
    }
}

/**
 * The bar above a screen. It grows with the device's text size.
 *
 * @param title the screen's name.
 * @param subtitle a smaller line under the name, if any.
 * @param actions the buttons at the end.
 * @param start the button at the start.
 */
@Composable
internal fun TopBar(
    title: String,
    subtitle: String?,
    actions: @Composable RowScope.() -> Unit = {},
    start: @Composable () -> Unit,
) {
    Row(
        modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp).padding(horizontal = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        start()
        Column(Modifier.weight(1f).padding(horizontal = 8.dp, vertical = 4.dp)) {
            Text(
                text = title,
                modifier = Modifier.semantics { heading() },
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
                style = MaterialTheme.typography.titleMedium,
            )
            if (subtitle != null) {
                Text(
                    text = subtitle,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    style = MaterialTheme.typography.labelMedium,
                )
            }
        }
        actions()
    }
    HorizontalDivider()
}

/**
 * Opens the workspace menu. It shows the first letter of the workspace's name.
 *
 * @param workspace the workspace.
 * @param onClick opens the menu.
 */
@Composable
internal fun WorkspaceButton(workspace: Workspace, onClick: () -> Unit) {
    val label = stringResource(R.string.workspace_menu, workspace.name)
    IconButton(onClick = onClick, modifier = Modifier.semantics { contentDescription = label }) {
        Box(
            modifier =
                Modifier
                    .clearAndSetSemantics {}
                    .background(
                        MaterialTheme.colorScheme.primaryContainer,
                        MaterialTheme.shapes.medium,
                    )
                    .sizeIn(minWidth = 32.dp, minHeight = 32.dp),
            contentAlignment = Alignment.Center,
        ) {
            Text(
                text = initialOf(workspace.name),
                color = MaterialTheme.colorScheme.onPrimaryContainer,
                style = MaterialTheme.typography.labelLarge,
            )
        }
    }
}

/**
 * Finds the first letter of a name, which can take more than one `Char`.
 *
 * @param name the name.
 * @return the letter in upper case, or nothing when the name is blank.
 */
private fun initialOf(name: String): String {
    val text = name.trim()
    if (text.isEmpty()) return ""
    return text.substring(0, text.offsetByCodePoints(0, 1)).uppercase()
}
