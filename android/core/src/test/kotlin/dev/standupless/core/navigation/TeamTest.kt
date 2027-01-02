package dev.standupless.core.navigation

import kotlin.time.Instant
import org.junit.Assert.assertEquals
import org.junit.Test

/** Tests for the order of the teams. */
class TeamTest {
    /** Teams are in the order of their names, and sub-teams follow their parent. */
    @Test
    fun putsSubTeamsUnderTheirParent() {
        val teams =
            listOf(
                team("c", "web"),
                team("b2", "Zebra", parentId = "b"),
                team("b1", "ant", parentId = "b"),
                team("b", "Mobile"),
                team("b11", "Deep", parentId = "b1"),
                team("a", "API"),
            )
        assertEquals(
            listOf("a" to 0, "b" to 0, "b1" to 1, "b11" to 2, "b2" to 1, "c" to 0),
            arrangeTeams(teams).map { it.id to it.depth },
        )
    }

    /** Teams that the person cannot open are left out, but not the teams under them. */
    @Test
    fun leavesOutTeamsThatCannotBeOpened() {
        val teams =
            listOf(
                team("retired").copy(retiredAt = Instant.fromEpochSeconds(1)),
                team("hidden").copy(private = true),
                team("mine").copy(private = true, isMember = true),
                team("under", parentId = "hidden"),
            )
        assertEquals(
            listOf("mine" to 0, "under" to 0),
            arrangeTeams(teams).map { it.id to it.depth },
        )
    }

    /** Teams that are each other's parents are still there. */
    @Test
    fun survivesALoop() {
        val teams = listOf(team("a", parentId = "b"), team("b", parentId = "a"))
        assertEquals(setOf("a", "b"), arrangeTeams(teams).map(Team::id).toSet())
    }
}
