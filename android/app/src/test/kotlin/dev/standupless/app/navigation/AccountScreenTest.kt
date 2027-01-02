package dev.standupless.app.navigation

import androidx.activity.compose.setContent
import androidx.annotation.StringRes
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.SemanticsNodeInteraction
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsSelected
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.isHeading
import androidx.compose.ui.test.junit4.AndroidComposeTestRule
import androidx.compose.ui.test.junit4.v2.createAndroidComposeRule
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.test.ext.junit.rules.ActivityScenarioRule
import dev.standupless.api.model.ProjectListRead
import dev.standupless.api.model.WorkspaceFeatures
import dev.standupless.api.model.WorkspaceReadAuthPolicyReason
import dev.standupless.app.FakeApi
import dev.standupless.app.MainActivity
import dev.standupless.app.R
import dev.standupless.app.TestApplication
import dev.standupless.app.design.StanduplessTheme
import dev.standupless.app.offline
import dev.standupless.app.project
import dev.standupless.app.team
import dev.standupless.app.workspace
import dev.standupless.core.navigation.AccountModel
import dev.standupless.core.navigation.LastWorkspaces
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

private const val WAIT: Long = 10_000

/** Tests for moving around a signed-in account. */
@RunWith(RobolectricTestRunner::class)
@Config(application = TestApplication::class)
class AccountScreenTest {
    /** Hosts the screens, and reads their Compose tree. */
    @get:Rule
    val compose: AndroidComposeTestRule<ActivityScenarioRule<MainActivity>, MainActivity> =
        createAndroidComposeRule<MainActivity>()

    private val api: FakeApi = FakeApi()
    private val opened: MutableList<String> = mutableListOf()
    private var signOuts: Int = 0

    /** Every part of the workspace is one tap away, and system back retraces the way. */
    @Test
    fun reachesEveryTabAndComesBack() {
        openWorkspaces()
        title(R.string.my_issues).assertIsDisplayed()
        tab(R.string.inbox).performClick()
        title(R.string.inbox).assertIsDisplayed()
        tab(R.string.inbox).assertIsSelected()
        tab(R.string.projects).performClick()
        waitFor(hasText("Project p"))
        tab(R.string.teams).performClick()
        waitFor(hasText("Team a")).performClick()
        waitFor(hasText("Team a") and isHeading())
        compose.onNode(hasContentDescription(text(R.string.back))).performClick()
        title(R.string.teams).assertIsDisplayed()

        waitFor(hasText("Team a")).performClick()
        pressBack()
        title(R.string.teams).assertIsDisplayed()
        pressBack()
        title(R.string.my_issues).assertIsDisplayed()
        assertFalse(compose.activity.isFinishing)
        pressBack()
        assertTrue(compose.activity.isFinishing)
    }

    /** A switch changes every screen, and nothing of the last workspace stays. */
    @Test
    fun switchesTheWorkspace() {
        openWorkspaces()
        tab(R.string.teams).performClick()
        waitFor(hasText("Team a"))
        openMenu("a")
        waitFor(hasText("Workspace b") and isRadioButton()).performClick()
        waitFor(hasText("Workspace b"))
        title(R.string.my_issues).assertIsDisplayed()
        tab(R.string.teams).performClick()
        waitFor(hasText("Team b"))
        assertGone(hasText("Team a"))
        assertGone(hasText("Workspace a"))
    }

    /** What the app does not have opens in the browser, in the workspace that is open. */
    @Test
    fun opensTheRestOnTheWeb() {
        openWorkspaces()
        val pages =
            mapOf(
                R.string.initiatives to "initiatives",
                R.string.roadmap to "roadmap",
                R.string.views to "views",
                R.string.settings to "settings",
            )
        pages.keys.forEach { label ->
            openMenu("a")
            waitFor(hasText(text(label))).performScrollTo().performClick()
        }
        tab(R.string.projects).performClick()
        waitFor(hasText("Project p")).performClick()
        tab(R.string.teams).performClick()
        waitFor(hasText("Team a")).performClick()
        listOf(R.string.cycles, R.string.documents).forEach { label ->
            waitFor(hasContentDescription(text(R.string.team_menu))).performClick()
            waitFor(hasText(text(label))).performClick()
        }
        val paths = pages.values + listOf("projects/p", "team/A/cycles", "team/A/documents")
        assertEquals(
            paths.map { path -> "https://example.com/w/slug-a/$path?in-app=1" },
            opened,
        )
    }

    /** What a workspace has turned off is not offered. */
    @Test
    fun hidesWhatIsTurnedOff() {
        val features = WorkspaceFeatures(documents = false, initiatives = false)
        api.onWorkspaces = { listOf(workspace("a").copy(features = features)) }
        api.onTeams = { listOf(team("a", "Team a")) }
        show()
        openMenu("a")
        waitFor(hasText(text(R.string.roadmap)))
        assertGone(hasText(text(R.string.initiatives)))
        pressBack()
        tab(R.string.teams).performClick()
        waitFor(hasText("Team a")).performClick()
        waitFor(hasContentDescription(text(R.string.team_menu))).performClick()
        waitFor(hasText(text(R.string.cycles)))
        assertGone(hasText(text(R.string.documents)))
    }

    /** Without a network the person can try again or sign out, and a working retry goes on. */
    @Test
    fun recoversFromBeingOffline() {
        api.onWorkspaces = { throw offline() }
        show()
        waitFor(hasText(text(R.string.failure_offline)))
        compose.onNode(hasText(text(R.string.sign_out))).performClick()
        assertEquals(1, signOuts)
        api.onWorkspaces = { listOf(workspace("a")) }
        compose.onNode(hasText(text(R.string.try_again))).performClick()
        waitFor(hasText("Workspace a"))
    }

    /** A list that fails keeps what it had, and an empty one says so. */
    @Test
    fun showsTheStateOfAList() {
        val account = openWorkspaces()
        api.onTeams = { throw offline() }
        tab(R.string.teams).performClick()
        waitFor(hasText(text(R.string.failure_offline)))
        api.onTeams = { listOf(team("a", "Team a")) }
        compose.onNode(hasText(text(R.string.try_again))).performClick()
        waitFor(hasText("Team a"))

        val teams = checkNotNull(account.state.value.open?.model).teams
        api.onTeams = { throw offline() }
        teams.load()
        waitFor(hasText(text(R.string.failure_offline)))
        compose.onNode(hasText("Team a")).assertIsDisplayed()
        api.onTeams = { emptyList() }
        teams.load()
        waitFor(hasText(text(R.string.no_teams)))
        assertGone(hasText(text(R.string.failure_offline)))
    }

    /** Somebody without a workspace is told so, and a new one opens after a check. */
    @Test
    fun waitsForTheFirstWorkspace() {
        show()
        waitFor(hasText(text(R.string.no_workspaces)))
        api.onWorkspaces = { listOf(workspace("a")) }
        compose.onNode(hasText(text(R.string.check_again))).performClick()
        waitFor(hasText("Workspace a"))
    }

    /** A workspace that refuses the sign-in says why, and the menu still works. */
    @Test
    fun explainsABlockedWorkspace() {
        val reason = WorkspaceReadAuthPolicyReason.SSO
        api.onWorkspaces = {
            listOf(workspace("a", isBlocked = true).copy(authPolicyReason = reason))
        }
        show()
        waitFor(hasText(text(R.string.blocked_single_sign_on)))
        openMenu("a")
        waitFor(hasText(text(R.string.sign_out))).performScrollTo().performClick()
        assertEquals(1, signOuts)
    }

    /** Each tab is there with its whole name when the text is as large as it gets. */
    @Test
    fun fitsLargeText() {
        RuntimeEnvironment.setFontScale(2f)
        openWorkspaces()
        tabs.forEach { label ->
            tab(label).assertIsDisplayed().performClick()
            title(label).assertIsDisplayed()
        }
        openMenu("a")
        waitFor(hasText(text(R.string.sign_out))).performScrollTo().assertIsDisplayed()
    }

    /** A tablet has the same tabs beside the screen. */
    @Test
    @Config(qualifiers = "w800dp-h1280dp")
    fun putsTheTabsBesideAWideScreen() {
        openWorkspaces()
        tabs.forEach { label ->
            tab(label).performClick()
            title(label).assertIsDisplayed()
        }
        val side = tab(R.string.inbox).fetchSemanticsNode().boundsInRoot
        assertTrue(side.right < title(R.string.projects).fetchSemanticsNode().boundsInRoot.left)
    }

    private val tabs: List<Int> =
        listOf(R.string.my_issues, R.string.inbox, R.string.teams, R.string.projects)

    /**
     * Shows an account with two workspaces, each with its own team and project.
     *
     * @return the account.
     */
    private fun openWorkspaces(): AccountModel {
        api.onWorkspaces = { listOf(workspace("a"), workspace("b")) }
        api.onTeams = { id -> listOf(team(id, "Team $id")) }
        api.onProjects = { ProjectListRead(projects = listOf(project("p"))) }
        return show().also { waitFor(hasText("Workspace a")) }
    }

    /**
     * Shows an account.
     *
     * @return the account.
     */
    private fun show(): AccountModel {
        val account = AccountModel("session", api, NoLastWorkspaces)
        compose.runOnUiThread {
            compose.activity.setContent {
                StanduplessTheme {
                    AccountScreen(account, "example.com", opened::add) { signOuts++ }
                }
            }
        }
        return account
    }

    /**
     * Opens the workspace menu.
     *
     * @param id the workspace that is open.
     */
    private fun openMenu(id: String) {
        val label = compose.activity.getString(R.string.workspace_menu, "Workspace $id")
        waitFor(hasContentDescription(label)).performClick()
    }

    /** Goes back as the system's button and gesture do. */
    private fun pressBack() {
        compose.runOnUiThread { compose.activity.onBackPressedDispatcher.onBackPressed() }
        compose.waitForIdle()
    }

    /**
     * Finds a tab.
     *
     * @param label its name.
     * @return it.
     */
    private fun tab(@StringRes label: Int): SemanticsNodeInteraction = compose.onNode(
        hasText(text(label)) and
            SemanticsMatcher.expectValue(SemanticsProperties.Role, Role.Tab),
    )

    /**
     * Finds the name above a screen.
     *
     * @param label the name.
     * @return it.
     */
    private fun title(@StringRes label: Int): SemanticsNodeInteraction =
        compose.onNode(hasText(text(label)) and isHeading())

    /**
     * Matches the workspaces in the menu.
     *
     * @return the matcher.
     */
    private fun isRadioButton(): SemanticsMatcher =
        SemanticsMatcher.expectValue(SemanticsProperties.Role, Role.RadioButton)

    /**
     * Waits until something is on the screen.
     *
     * @param matcher finds it.
     * @return it.
     */
    private fun waitFor(matcher: SemanticsMatcher): SemanticsNodeInteraction {
        compose.waitUntil(WAIT) { compose.onAllNodes(matcher).fetchSemanticsNodes().size == 1 }
        return compose.onNode(matcher)
    }

    /**
     * Checks that something is not on the screen.
     *
     * @param matcher finds it.
     */
    private fun assertGone(matcher: SemanticsMatcher) {
        compose.onNode(matcher).assertDoesNotExist()
    }

    /**
     * Reads one of the app's texts.
     *
     * @param id the text.
     * @return it, in the test's language.
     */
    private fun text(@StringRes id: Int): String = compose.activity.getString(id)
}

/** Remembers nothing. */
private object NoLastWorkspaces : LastWorkspaces {
    override fun find(accountId: String): String? = null

    override fun remember(accountId: String, workspaceId: String) = Unit
}
