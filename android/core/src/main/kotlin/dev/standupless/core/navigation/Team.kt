package dev.standupless.core.navigation

import dev.standupless.api.model.TeamRead

/**
 * A team as the list of teams shows it.
 *
 * @property id the team's id.
 * @property name the team's name.
 * @property keyPrefix what its issue keys start with, which also names it in web addresses.
 * @property depth how many teams in the list it is under.
 */
public data class Team(val id: String, val name: String, val keyPrefix: String, val depth: Int)

/**
 * Arranges the teams that a person can open, each followed by its sub-teams.
 *
 * Retired teams are left out, and so are private ones that the person is not in. A team whose
 * parent is not there counts as one without a parent.
 *
 * @param teams the workspace's teams.
 * @return the teams in the order of the list.
 */
internal fun arrangeTeams(teams: List<TeamRead>): List<Team> {
    val open = teams.filter { team -> team.retiredAt == null && (!team.private || team.isMember) }
    val ids = open.map(TeamRead::id).toSet()
    val byParent =
        open
            .sortedWith(compareBy(String.CASE_INSENSITIVE_ORDER, TeamRead::name))
            .groupBy { team -> team.parentTeamId?.takeIf { parent -> parent in ids } }
    val arranged = LinkedHashMap<String, Team>()

    fun add(team: TeamRead, depth: Int) {
        if (team.id in arranged) return
        arranged[team.id] = Team(team.id, team.name, team.keyPrefix, depth)
        byParent[team.id].orEmpty().forEach { child -> add(child, depth + 1) }
    }

    byParent[null].orEmpty().forEach { team -> add(team, 0) }
    open.forEach { team -> add(team, 0) }
    return arranged.values.toList()
}
