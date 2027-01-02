package dev.standupless.core.navigation

import dev.standupless.api.model.WorkspaceRead
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.isActive
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNotSame
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test

/** Tests for the workspaces of an account. */
class AccountModelTest {
    private val api: FakeApi = FakeApi()
    private val lastWorkspaces: FakeLastWorkspaces = FakeLastWorkspaces()
    private val accounts: MutableList<AccountModel> = mutableListOf()

    /** Ends what a test left running. */
    @After
    fun stop() {
        accounts.forEach(AccountModel::close)
    }

    /** The person comes back to the workspace they left, and each account has its own. */
    @Test
    fun remembersTheWorkspaceOfEachAccount() {
        api.onWorkspaces = { listOf(workspace("a"), workspace("b")) }
        val first = signIn()
        assertEquals("a", first.settle().open?.workspace?.id)
        first.switchTo("b")
        assertEquals("b", first.state.value.open?.workspace?.id)
        assertEquals("b", signIn().settle().open?.workspace?.id)

        api.accountId = "account-2"
        assertEquals("a", signIn().settle().open?.workspace?.id)
    }

    /** A switch drops everything of the last workspace, and a late answer changes nothing. */
    @Test
    fun keepsNothingAcrossASwitch() {
        api.onWorkspaces = { listOf(workspace("a"), workspace("b")) }
        val late = CompletableDeferred<Unit>()
        api.onTeams = { id ->
            if (id == "a") late.await()
            listOf(team("team-of-$id"))
        }
        val account = signIn()
        val old = checkNotNull(account.settle().open?.model)
        old.navigator.open(Screen.Issue("ABC-1"))
        val kept = old.navigator.state.value.current.keep(::Kept)
        old.teams.load()

        account.switchTo("b")
        val new = checkNotNull(account.state.value.open?.model)
        assertNotSame(old, new)
        assertFalse(kept.scope.isActive)
        assertEquals(Screen.Root(Tab.MY_ISSUES), new.navigator.state.value.current.screen)
        new.teams.load()
        late.complete(Unit)
        val teams = new.teams.state.waitFor { it.value != null }.value
        assertEquals(listOf("team-of-b"), teams?.map(Team::id))
        assertNull(old.teams.state.value.value)
    }

    /** A reload brings a new name without moving the person, and a failure changes nothing. */
    @Test
    fun staysInTheWorkspaceOnAReload() {
        api.onWorkspaces = { listOf(workspace("a")) }
        val account = signIn()
        val model = account.settle().open?.model
        api.onWorkspaces = { listOf(workspace("new"), workspace("a").copy(name = "Renamed")) }
        account.load()
        val renamed = account.state.waitFor { it.open?.workspace?.name == "Renamed" }
        assertSame(model, renamed.open?.model)

        api.onWorkspaces = { throw offline() }
        account.load()
        val failed = account.state.waitFor { it.workspaces.failure != null }
        assertEquals(LoadFailure.OFFLINE, failed.workspaces.failure)
        assertSame(model, failed.open?.model)
        assertEquals(2, failed.workspaces.value?.size)
    }

    /** Somebody who was taken out of the open workspace lands in another one, or in none. */
    @Test
    fun leavesAWorkspaceThatIsGone() {
        api.onWorkspaces = { listOf(workspace("a"), workspace("b")) }
        val account = signIn()
        account.settle()
        api.onWorkspaces = { listOf(workspace("b")) }
        account.load()
        assertNotNull(account.state.waitFor { it.open?.workspace?.id == "b" }.open?.model)
        api.onWorkspaces = { emptyList() }
        account.load()
        assertEquals(emptyList<Workspace>(), account.state.waitFor { it.open == null }.list())
    }

    /** Nothing is held of a workspace that refuses the sign-in, even if it was open before. */
    @Test
    fun holdsNothingOfABlockedWorkspace() {
        api.onWorkspaces = { listOf(workspace("a", isBlocked = true), workspace("b")) }
        val account = signIn()
        assertEquals("b", account.settle().open?.workspace?.id)
        account.switchTo("a")
        assertEquals(WorkspaceBlock.SIGN_IN_METHOD, account.state.value.open?.workspace?.block)
        assertNull(account.state.value.open?.model)

        account.switchTo("b")
        api.onWorkspaces = { listOf<WorkspaceRead>(workspace("b", isBlocked = true)) }
        account.load()
        assertNull(account.state.waitFor { it.open?.workspace?.block != null }.open?.model)
    }

    /** Once the account is closed it shows nothing, and nothing opens in it again. */
    @Test
    fun showsNothingAfterItIsClosed() {
        api.onWorkspaces = { listOf(workspace("a")) }
        val account = signIn()
        val model = checkNotNull(account.settle().open?.model)
        val kept = model.navigator.state.value.current.keep(::Kept)
        assertTrue(kept.scope.isActive)
        account.close()
        account.load()
        account.switchTo("a")
        assertEquals(AccountState(), account.state.value)
        assertFalse(kept.scope.isActive)
    }

    /**
     * Opens the account as a new sign-in does.
     *
     * @return the account.
     */
    private fun signIn(): AccountModel =
        AccountModel("session", api, lastWorkspaces).also(accounts::add)

    /**
     * Waits until the workspaces are there.
     *
     * @return what is known then.
     */
    private fun AccountModel.settle(): AccountState = state.waitFor { it.open != null }

    /**
     * Reads the workspaces.
     *
     * @return them, or `null` when they are not known.
     */
    private fun AccountState.list(): List<Workspace>? = workspaces.value

    /**
     * What a screen could keep.
     *
     * @property scope the visit's scope.
     */
    private class Kept(val scope: CoroutineScope)
}
