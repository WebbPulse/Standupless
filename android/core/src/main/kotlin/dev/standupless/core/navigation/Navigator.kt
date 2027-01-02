package dev.standupless.core.navigation

import java.util.UUID
import kotlin.reflect.KClass
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.job

/** The parts of a workspace that are always one tap away. The first is where the app starts. */
public enum class Tab {
    /** The issues assigned to the person. */
    MY_ISSUES,

    /** The person's notifications. */
    INBOX,

    /** The workspace's teams. */
    TEAMS,

    /** The workspace's projects. */
    PROJECTS,
}

/** Somewhere a person can be in a workspace. */
public sealed interface Screen {
    /**
     * The first screen of a tab.
     *
     * @property tab the tab.
     */
    public data class Root(val tab: Tab) : Screen

    /**
     * The issues of a team.
     *
     * @property teamId the team's id.
     */
    public data class TeamIssues(val teamId: String) : Screen

    /**
     * One issue.
     *
     * @property key the issue's key, such as `ABC-1`.
     */
    public data class Issue(val key: String) : Screen
}

/**
 * One visit to a screen, which holds what the screen keeps until the person leaves it.
 *
 * @property screen what it shows.
 * @param parent ends the visit's work when it is cancelled.
 */
public class ScreenEntry internal constructor(public val screen: Screen, parent: CoroutineScope) {
    /** Tells this visit from every other one, also from those of earlier launches. */
    public val id: String = UUID.randomUUID().toString()
    private val scope: CoroutineScope =
        CoroutineScope(parent.coroutineContext + SupervisorJob(parent.coroutineContext.job))
    private val models: MutableMap<KClass<*>, Any> = mutableMapOf()

    /**
     * Gives the screen its model, which lives on while other screens cover this one.
     *
     * Call it from the main thread.
     *
     * @param T the model's type. A visit has one model of each type.
     * @param create makes the model the first time. Its scope ends with the visit.
     * @return the model.
     */
    public inline fun <reified T : Any> keep(noinline create: (CoroutineScope) -> T): T =
        keep(T::class, create) as T

    /**
     * Finds or makes a model.
     *
     * @param type the model's type.
     * @param create makes the model the first time.
     * @return the model.
     */
    @PublishedApi
    internal fun keep(type: KClass<*>, create: (CoroutineScope) -> Any): Any =
        models.getOrPut(type) { create(scope) }

    /** Ends the visit's work. */
    internal fun close() {
        scope.cancel()
    }
}

/**
 * Where a person is in a workspace, and how they got there.
 *
 * @property tab the open tab.
 * @property stacks the visits of each tab, from its first screen to the one on top.
 */
public data class NavigationState(val tab: Tab, val stacks: Map<Tab, List<ScreenEntry>>) {
    /** The visit on the screen. */
    public val current: ScreenEntry
        get() = stacks.getValue(tab).last()

    /** Whether going back stays in the app. */
    public val canGoBack: Boolean
        get() = tab != Tab.entries.first() || stacks.getValue(tab).size > 1
}

/**
 * Moves a person through one workspace. Each tab keeps its place while another one is open.
 *
 * Call it from the main thread.
 *
 * @param scope ends the work of every screen when it is cancelled.
 */
public class Navigator(private val scope: CoroutineScope) {
    private val places: MutableStateFlow<NavigationState> =
        MutableStateFlow(
            NavigationState(
                tab = Tab.entries.first(),
                stacks =
                    Tab.entries.associateWith { tab ->
                        listOf(ScreenEntry(Screen.Root(tab), scope))
                    },
            ),
        )

    /** Where the person is. */
    public val state: StateFlow<NavigationState> = places.asStateFlow()

    /**
     * Opens a screen on top of the open tab. A second tap on the same thing does nothing.
     *
     * @param screen the screen.
     */
    public fun open(screen: Screen) {
        val now = places.value
        if (now.current.screen == screen) return
        show(now.stacks.getValue(now.tab) + ScreenEntry(screen, scope))
    }

    /**
     * Goes back to the screen below, or else to the first tab.
     *
     * @return whether there was anything to go back to in the app.
     */
    public fun back(): Boolean {
        val now = places.value
        if (!now.canGoBack) return false
        val stack = now.stacks.getValue(now.tab)
        if (stack.size > 1) show(stack.dropLast(1)) else choose(Tab.entries.first())
        return true
    }

    /**
     * Opens a tab where the person left it, or takes the open one back to its first screen.
     *
     * @param tab the tab.
     */
    public fun choose(tab: Tab) {
        val now = places.value
        if (tab == now.tab) {
            show(now.stacks.getValue(tab).take(1))
        } else {
            places.value = now.copy(tab = tab)
        }
    }

    /**
     * Replaces the visits of the open tab, and ends those that are gone.
     *
     * @param stack the visits that stay, and any new one.
     */
    private fun show(stack: List<ScreenEntry>) {
        val now = places.value
        val closed = now.stacks.getValue(now.tab) - stack.toSet()
        places.value = now.copy(stacks = now.stacks + (now.tab to stack))
        closed.forEach(ScreenEntry::close)
    }
}
