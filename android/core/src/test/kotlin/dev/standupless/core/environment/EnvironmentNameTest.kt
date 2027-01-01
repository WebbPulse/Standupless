package dev.standupless.core.environment

import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test

/** Tests for looking up an [EnvironmentName]. */
class EnvironmentNameTest {
    /** Each id leads back to its own environment. */
    @Test
    fun findsEachEnvironmentByItsId() {
        assertEquals(EnvironmentName.PRODUCTION, EnvironmentName.fromId("production"))
        assertEquals(EnvironmentName.STAGING, EnvironmentName.fromId("staging"))
    }

    /** An unknown id fails instead of falling back to an environment. */
    @Test
    fun rejectsAnUnknownId() {
        assertThrows(IllegalArgumentException::class.java) { EnvironmentName.fromId("Production") }
    }
}
