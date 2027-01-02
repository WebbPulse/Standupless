package dev.standupless.core.navigation

import dev.standupless.api.StanduplessApi
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.cancel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

/** Remembers which workspace each account had open last on this device. */
public interface LastWorkspaces {
    /**
     * Finds the workspace that an account had open last.
     *
     * @param accountId the account.
     * @return the workspace's id, or `null` when none is known.
     */
    public fun find(accountId: String): String?

    /**
     * Writes down the workspace that an account has open.
     *
     * @param accountId the account.
     * @param workspaceId the workspace's id.
     */
    public fun remember(accountId: String, workspaceId: String)
}

/**
 * The workspace that the person is in.
 *
 * @property workspace what it is called and whether it can be used.
 * @property model what the app holds of it, or `null` when it refuses the sign-in.
 */
public data class OpenWorkspace(val workspace: Workspace, val model: WorkspaceModel?)

/**
 * What the app knows about the account.
 *
 * @property workspaces the workspaces that it belongs to.
 * @property open the one the person is in, or `null` when none could be opened yet.
 */
public data class AccountState(
    val workspaces: LoadState<List<Workspace>> = LoadState(),
    val open: OpenWorkspace? = null,
)

/**
 * The signed-in account with its workspaces. A new sign-in gets a new one.
 *
 * @property id the id of the session that it belongs to.
 * @param api calls the API as the account.
 * @param lastWorkspaces remembers the open workspace for the next launch.
 */
public class AccountModel(
    public val id: String,
    private val api: StanduplessApi,
    private val lastWorkspaces: LastWorkspaces,
) {
    private val scope: CoroutineScope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private val memberships: Loader<Memberships> = Loader(scope, ::fetch)
    private val known: MutableStateFlow<AccountState> = MutableStateFlow(AccountState())

    /** What is known so far. */
    public val state: StateFlow<AccountState> = known.asStateFlow()

    init {
        scope.launch { memberships.state.collect(::adopt) }
        load()
    }

    /** Loads the workspaces, and opens one when none is open. */
    public fun load() {
        memberships.load()
    }

    /**
     * Opens another workspace, and drops everything that the app held of the last one.
     *
     * @param workspaceId the workspace's id. One that the account is not in does nothing.
     */
    @Synchronized
    public fun switchTo(workspaceId: String) {
        if (!scope.isActive) return
        val now = known.value
        val next = now.workspaces.value?.find { it.id == workspaceId } ?: return
        show(now.copy(open = reopen(now.open, next)))
        memberships.state.value.value?.let { found ->
            lastWorkspaces.remember(found.accountId, next.id)
        }
    }

    /** Ends the account's work. */
    @Synchronized
    internal fun close() {
        scope.cancel()
        known.value = AccountState()
    }

    /**
     * Takes over what a load found.
     *
     * The open workspace stays open unless the account has left it.
     *
     * @param loaded what is known about the memberships.
     */
    @Synchronized
    private fun adopt(loaded: LoadState<Memberships>) {
        if (!scope.isActive) return
        val now = known.value
        val found = loaded.value
        val workspaces = LoadState(found?.workspaces, loaded.failure, loaded.isLoading)
        if (found == null) {
            show(now.copy(workspaces = workspaces))
            return
        }
        val openId = now.open?.workspace?.id ?: lastWorkspaces.find(found.accountId)
        val next = found.workspaces.preferred(openId)
        show(AccountState(workspaces, next?.let { reopen(now.open, it) }))
    }

    /**
     * Shows a state, and ends the work of a workspace that is not in it.
     *
     * @param next the state.
     */
    private fun show(next: AccountState) {
        val last = known.value.open?.model
        known.value = next
        if (last !== next.open?.model) last?.close()
    }

    /**
     * Opens a workspace, and keeps what the app holds of it when it is open already.
     *
     * @param open the workspace that is open now, if any.
     * @param next the workspace to open.
     * @return it, without a model when it refuses the sign-in.
     */
    private fun reopen(open: OpenWorkspace?, next: Workspace): OpenWorkspace {
        if (next.block != null) return OpenWorkspace(next, null)
        val kept = open?.model?.takeIf { it.id == next.id }
        return OpenWorkspace(next, kept ?: WorkspaceModel(next.id, api, scope))
    }

    /**
     * Gets whose account it is and the workspaces that it is in.
     *
     * @return both.
     */
    private suspend fun fetch(): Memberships = coroutineScope {
        val user = async { api.readCurrentUser() }
        val workspaces = api.listWorkspaces().workspaces.map { it.toWorkspace() }
        Memberships(user.await().id, workspaces)
    }
}

/**
 * Who the account is and where it belongs.
 *
 * @property accountId the person's id, which stays the same from one sign-in to the next.
 * @property workspaces the workspaces, in the API's order.
 */
private data class Memberships(val accountId: String, val workspaces: List<Workspace>)
