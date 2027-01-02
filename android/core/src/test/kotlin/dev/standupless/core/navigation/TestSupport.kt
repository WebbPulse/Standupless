package dev.standupless.core.navigation

import dev.standupless.api.ApiException
import dev.standupless.api.StanduplessApi
import dev.standupless.api.model.CountsRead
import dev.standupless.api.model.ListProjectsSort
import dev.standupless.api.model.NotificationChannels
import dev.standupless.api.model.ProjectListRead
import dev.standupless.api.model.ProjectRead
import dev.standupless.api.model.ProjectReadStatus
import dev.standupless.api.model.TeamListRead
import dev.standupless.api.model.TeamRead
import dev.standupless.api.model.UserRead
import dev.standupless.api.model.WorkspaceListRead
import dev.standupless.api.model.WorkspaceRead
import java.io.IOException
import java.lang.reflect.Proxy
import java.util.concurrent.ConcurrentHashMap
import kotlin.time.Duration.Companion.seconds
import kotlin.time.Instant
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout

private val LONG_AGO: Instant = Instant.fromEpochSeconds(0)

private val unexpected: StanduplessApi =
    Proxy.newProxyInstance(
        StanduplessApi::class.java.classLoader,
        arrayOf(StanduplessApi::class.java),
    ) { _, method, _ -> error("Unexpected call of ${method.name}") } as StanduplessApi

/** An API that a test controls. It fails a test that makes any other call. */
internal class FakeApi : StanduplessApi by unexpected {
    /** Whose account it is. */
    @Volatile
    var accountId: String = "account-1"

    /** Answers the list of workspaces. */
    @Volatile
    var onWorkspaces: suspend () -> List<WorkspaceRead> = { emptyList() }

    /** Answers the list of teams, given the workspace. */
    @Volatile
    var onTeams: suspend (String) -> List<TeamRead> = { emptyList() }

    /** Answers a page of projects, given the cursor. */
    @Volatile
    var onProjects: suspend (String?) -> ProjectListRead = { ProjectListRead(projects = listOf()) }

    override suspend fun readCurrentUser(): UserRead = UserRead(
        displayName = "Ada",
        email = "ada@example.com",
        emailNotifications = false,
        emailVerified = true,
        id = accountId,
        notificationPreferences = emptyMap<String, NotificationChannels>(),
    )

    override suspend fun listWorkspaces(): WorkspaceListRead = WorkspaceListRead(onWorkspaces())

    override suspend fun listTeams(workspaceId: String, parentTeamId: String?): TeamListRead =
        TeamListRead(onTeams(workspaceId))

    override suspend fun listProjects(
        workspaceId: String,
        teamId: String?,
        status: String?,
        initiativeId: String?,
        cursor: String?,
        limit: Long?,
        includeSubTeams: Boolean?,
        isBlocked: Boolean?,
        isBlocking: Boolean?,
        customerId: List<String>?,
        customerIdNot: List<String>?,
        sort: ListProjectsSort?,
        labelId: List<String>?,
        includeArchived: Boolean?,
        health: List<String>?,
        priority: List<String>?,
        memberId: List<String>?,
        startDateBefore: String?,
        startDateAfter: String?,
        targetDateBefore: String?,
        targetDateAfter: String?,
        updatedWithinDays: Long?,
        notUpdatedWithinDays: Long?,
        ids: List<String>?,
        q: String?,
    ): ProjectListRead = onProjects(cursor)
}

/** Remembers workspaces in memory. */
internal class FakeLastWorkspaces : LastWorkspaces {
    /** The open workspace of each account. */
    val ids: MutableMap<String, String> = ConcurrentHashMap()

    override fun find(accountId: String): String? = ids[accountId]

    override fun remember(accountId: String, workspaceId: String) {
        ids[accountId] = workspaceId
    }
}

/**
 * Creates the error of a device without a network.
 *
 * @return the error.
 */
internal fun offline(): ApiException = ApiException.Connection(IOException("No network"))

/**
 * Creates a workspace.
 *
 * @param id its id, which its name and slug are made of.
 * @param isBlocked whether it refuses the sign-in.
 * @return the workspace as the API answers it.
 */
internal fun workspace(id: String, isBlocked: Boolean = false): WorkspaceRead = WorkspaceRead(
    authPolicyBlocked = isBlocked,
    createdAt = LONG_AGO,
    id = id,
    name = "Workspace $id",
    plan = "free",
    slug = "slug-$id",
)

/**
 * Creates a team.
 *
 * @param id its id.
 * @param name its name.
 * @param parentId the team it is under, if any.
 * @return the team as the API answers it.
 */
internal fun team(id: String, name: String = id, parentId: String? = null): TeamRead = TeamRead(
    createdAt = LONG_AGO,
    estimateScale = "none",
    id = id,
    keyPrefix = id.uppercase(),
    name = name,
    parentTeamId = parentId,
    updatedAt = LONG_AGO,
    workspaceId = "workspace-1",
)

/**
 * Creates a project.
 *
 * @param id its id, which its name is made of.
 * @return the project as the API answers it.
 */
internal fun project(id: String): ProjectRead = ProjectRead(
    counts = CountsRead(),
    createdAt = LONG_AGO,
    createdBy = "account-1",
    name = "Project $id",
    projectId = id,
    status = ProjectReadStatus.PLANNED,
    teamId = "team-1",
    teamIds = listOf("team-1"),
    updatedAt = LONG_AGO,
    workspaceId = "workspace-1",
)

/**
 * Waits for a value that a test expects.
 *
 * @param T the type of the values.
 * @param isExpected tells whether a value is the expected one.
 * @return the value.
 */
internal fun <T> Flow<T>.waitFor(isExpected: (T) -> Boolean): T = runBlocking {
    withTimeout(5.seconds) { first { value -> isExpected(value) } }
}
