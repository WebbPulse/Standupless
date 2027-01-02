package dev.standupless.core.navigation

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.isActive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotSame
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test

/** Tests for moving through a workspace. */
class NavigatorTest {
    private val navigator: Navigator = Navigator(CoroutineScope(Job()))

    private val current: ScreenEntry
        get() = navigator.state.value.current

    /** Back goes down the tab, then to the first tab, and then leaves the app. */
    @Test
    fun goesBackOneStepAtATime() {
        navigator.choose(Tab.TEAMS)
        navigator.open(Screen.TeamIssues("team-1"))
        navigator.open(Screen.Issue("ABC-1"))
        val visited =
            generateSequence { current.screen.takeIf { navigator.back() } }.toList() +
                current.screen
        assertEquals(
            listOf(
                Screen.Issue("ABC-1"),
                Screen.TeamIssues("team-1"),
                Screen.Root(Tab.TEAMS),
                Screen.Root(Tab.MY_ISSUES),
            ),
            visited,
        )
        assertFalse(navigator.state.value.canGoBack)
    }

    /** A tab is where the person left it, and choosing it again leads to its first screen. */
    @Test
    fun keepsThePlaceInEachTab() {
        navigator.choose(Tab.TEAMS)
        navigator.open(Screen.TeamIssues("team-1"))
        val visit = current
        navigator.choose(Tab.INBOX)
        navigator.choose(Tab.TEAMS)
        assertSame(visit, current)
        navigator.choose(Tab.TEAMS)
        assertEquals(Screen.Root(Tab.TEAMS), current.screen)
    }

    /** Two taps on the same thing open it once. */
    @Test
    fun ignoresASecondTap() {
        navigator.open(Screen.Issue("ABC-1"))
        navigator.open(Screen.Issue("ABC-1"))
        navigator.back()
        assertEquals(Screen.Root(Tab.MY_ISSUES), current.screen)
    }

    /** A screen keeps its model while another one covers it, and a later visit gets a new one. */
    @Test
    fun keepsAModelForOneVisit() {
        navigator.open(Screen.TeamIssues("team-1"))
        val visit = current
        val model = visit.keep(::Model)
        navigator.open(Screen.Issue("ABC-1"))
        navigator.back()
        assertSame(model, current.keep(::Model))
        assertTrue(model.scope.isActive)

        navigator.back()
        assertFalse(model.scope.isActive)
        navigator.open(Screen.TeamIssues("team-1"))
        assertNotSame(model, current.keep(::Model))
    }

    /**
     * What a screen could keep.
     *
     * @property scope the visit's scope.
     */
    private class Model(val scope: CoroutineScope)
}
