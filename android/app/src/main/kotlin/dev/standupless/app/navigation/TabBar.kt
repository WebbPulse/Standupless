package dev.standupless.app.navigation

import androidx.annotation.DrawableRes
import androidx.annotation.StringRes
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import dev.standupless.app.R
import dev.standupless.core.navigation.Tab

/**
 * The tabs under the screen of a phone.
 *
 * @param open the open tab.
 * @param onChoose opens a tab.
 */
@Composable
internal fun BottomTabs(open: Tab, onChoose: (Tab) -> Unit) {
    Row(Modifier.fillMaxWidth().selectableGroup()) {
        Tab.entries.forEach { tab ->
            TabItem(tab, tab == open, Modifier.weight(1f)) { onChoose(tab) }
        }
    }
}

/**
 * The tabs beside the screen of a tablet or a phone on its side.
 *
 * @param open the open tab.
 * @param onChoose opens a tab.
 */
@Composable
internal fun SideTabs(open: Tab, onChoose: (Tab) -> Unit) {
    Column(
        modifier =
            Modifier
                .width(96.dp)
                .fillMaxHeight()
                .verticalScroll(rememberScrollState())
                .selectableGroup(),
    ) {
        Tab.entries.forEach { tab ->
            TabItem(tab, tab == open, Modifier.fillMaxWidth()) { onChoose(tab) }
        }
    }
}

/**
 * One tab, whose name wraps when the text is large.
 *
 * @param tab the tab.
 * @param isOpen whether it is the open one.
 * @param modifier the modifier for the tab.
 * @param onClick opens it.
 */
@Composable
private fun TabItem(tab: Tab, isOpen: Boolean, modifier: Modifier, onClick: () -> Unit) {
    val colors = MaterialTheme.colorScheme
    val color = if (isOpen) colors.primary else colors.onSurfaceVariant
    Column(
        modifier =
            modifier
                .selectable(selected = isOpen, role = Role.Tab, onClick = onClick)
                .heightIn(min = 56.dp)
                .padding(horizontal = 4.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(2.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Icon(painterResource(iconFor(tab)), contentDescription = null, tint = color)
        Text(
            text = stringResource(labelFor(tab)),
            color = color,
            style = MaterialTheme.typography.labelMedium,
            textAlign = TextAlign.Center,
        )
    }
}

/**
 * Names a tab.
 *
 * @param tab the tab.
 * @return the name's resource.
 */
@StringRes
private fun labelFor(tab: Tab): Int = when (tab) {
    Tab.MY_ISSUES -> R.string.my_issues
    Tab.INBOX -> R.string.inbox
    Tab.TEAMS -> R.string.teams
    Tab.PROJECTS -> R.string.projects
}

/**
 * Finds a tab's icon.
 *
 * @param tab the tab.
 * @return the icon's resource.
 */
@DrawableRes
private fun iconFor(tab: Tab): Int = when (tab) {
    Tab.MY_ISSUES -> R.drawable.ic_my_issues
    Tab.INBOX -> R.drawable.ic_inbox
    Tab.TEAMS -> R.drawable.ic_teams
    Tab.PROJECTS -> R.drawable.ic_projects
}
