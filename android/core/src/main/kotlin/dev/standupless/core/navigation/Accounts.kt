package dev.standupless.core.navigation

import dev.standupless.core.session.SignedInSession
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

/**
 * Holds the signed-in account, and drops everything of it once its session is over.
 *
 * Use one for the whole app.
 *
 * @param sessions the session under way, if any.
 * @param lastWorkspaces remembers the open workspace for the next launch.
 */
public class Accounts(
    private val sessions: StateFlow<SignedInSession?>,
    private val lastWorkspaces: LastWorkspaces,
) {
    private val active: MutableStateFlow<AccountModel?> = MutableStateFlow(null)

    /** The account of the last session. Check its id, because it can lag behind the session. */
    public val current: StateFlow<AccountModel?> = active.asStateFlow()

    init {
        CoroutineScope(Dispatchers.Default).launch {
            sessions.collect { session ->
                active.value?.close()
                active.value =
                    session?.let { opened -> AccountModel(opened.id, opened.api, lastWorkspaces) }
            }
        }
    }
}
