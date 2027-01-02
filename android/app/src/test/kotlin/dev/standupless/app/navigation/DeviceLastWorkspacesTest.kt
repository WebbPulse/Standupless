package dev.standupless.app.navigation

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment

/** Tests for remembering the open workspace on the device. */
@RunWith(RobolectricTestRunner::class)
class DeviceLastWorkspacesTest {
    /** The next launch finds each account's own workspace. */
    @Test
    fun remembersEachAccountsWorkspace() {
        val app = RuntimeEnvironment.getApplication()
        DeviceLastWorkspaces(app).remember("account-1", "workspace-1")
        val later = DeviceLastWorkspaces(app)
        assertEquals("workspace-1", later.find("account-1"))
        assertNull(later.find("account-2"))
    }
}
