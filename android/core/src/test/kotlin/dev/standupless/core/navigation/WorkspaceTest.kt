package dev.standupless.core.navigation

import dev.standupless.api.model.WorkspaceFeatures
import dev.standupless.api.model.WorkspaceReadAuthPolicyReason
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Tests for what the app reads from a workspace. */
class WorkspaceTest {
    /** Every reason for refusing a sign-in has its message, even one from a newer server. */
    @Test
    fun readsWhyAWorkspaceIsBlocked() {
        val reasons =
            mapOf(
                WorkspaceReadAuthPolicyReason.TWO_FACTOR to WorkspaceBlock.TWO_FACTOR,
                WorkspaceReadAuthPolicyReason.SSO to WorkspaceBlock.SINGLE_SIGN_ON,
                WorkspaceReadAuthPolicyReason.SIGN_IN_METHOD to WorkspaceBlock.SIGN_IN_METHOD,
                WorkspaceReadAuthPolicyReason("new") to WorkspaceBlock.SIGN_IN_METHOD,
                null to WorkspaceBlock.SIGN_IN_METHOD,
            )
        reasons.forEach { (reason, block) ->
            val read = workspace("a", isBlocked = true).copy(authPolicyReason = reason)
            assertEquals(block, read.toWorkspace().block)
        }
        assertNull(workspace("a").toWorkspace().block)
    }

    /** What a workspace has turned off is not offered. */
    @Test
    fun readsTheFeatures() {
        assertTrue(workspace("a").toWorkspace().hasInitiatives)
        val features = WorkspaceFeatures(documents = false, initiatives = false)
        val workspace = workspace("a").copy(features = features).toWorkspace()
        assertFalse(workspace.hasInitiatives)
        assertFalse(workspace.hasDocuments)
    }

    /** The last workspace comes first, then one that accepts the sign-in, then any. */
    @Test
    fun prefersTheLastWorkspace() {
        val blocked = workspace("a", isBlocked = true).toWorkspace()
        val open = workspace("b").toWorkspace()
        assertEquals(blocked, listOf(blocked, open).preferred("a"))
        assertEquals(open, listOf(blocked, open).preferred("gone"))
        assertEquals(blocked, listOf(blocked).preferred(null))
        assertNull(emptyList<Workspace>().preferred("a"))
    }

    /** Addresses say that an app opened them, and cannot be steered elsewhere by a name. */
    @Test
    fun writesWebAddresses() {
        assertEquals(
            "https://standupless.dev/w/acme/settings?in-app=1",
            webAddress("standupless.dev", "acme", WebPage.SETTINGS),
        )
        assertEquals(
            "https://standupless.dev/w/acme/projects/a%2F..%3Fb%20c?in-app=1",
            webAddress("standupless.dev", "acme", "projects", "a/..?b c"),
        )
    }
}
