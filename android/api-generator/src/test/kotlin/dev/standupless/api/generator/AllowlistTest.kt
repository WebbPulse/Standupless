package dev.standupless.api.generator

import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test

/** Tests for reading the operation list that both apps share. */
class AllowlistTest {
    /** Only the filter's operations count, not the other lists in the file. */
    @Test
    fun readsTheOperations() {
        val configuration =
            """
            generate:
              - types
            filter:
              operations:
                - read_user_get

                # Writing
                - update_user_patch
            namingStrategy: idiomatic
            """.trimIndent()
        assertEquals(setOf("read_user_get", "update_user_patch"), readAllowlist(configuration))
    }

    /** A filter this reader does not understand fails, because the apps would differ. */
    @Test
    fun rejectsAnyOtherFilter() {
        listOf(
            "generate:\n  - types",
            "filter:\n",
            "filter:\n  operations:\n",
            "filter:\n  tags:\n    - users",
            "filter:\n  operations:\n    - read_user_get\n  tags:\n    - users",
        ).forEach { configuration ->
            assertThrows(configuration, IllegalArgumentException::class.java) {
                readAllowlist(configuration)
            }
        }
    }
}
