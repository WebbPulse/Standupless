package dev.standupless.core.navigation

import dev.standupless.api.model.ProjectListRead
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import org.junit.Assert.assertEquals
import org.junit.Test

/** Tests for the list of projects. */
class ProjectsModelTest {
    /** The list has the projects of every page. */
    @Test
    fun loadsEveryPage() {
        val api = FakeApi()
        api.onProjects = { cursor ->
            if (cursor == null) {
                ProjectListRead(nextCursor = "next", projects = listOf(project("a")))
            } else {
                ProjectListRead(projects = listOf(project(cursor)))
            }
        }
        val model = ProjectsModel("workspace-1", api, CoroutineScope(Dispatchers.Default))
        model.projects.load()
        val projects = model.projects.state.waitFor { !it.isLoading }.value
        assertEquals(listOf("a", "next"), projects?.map(Project::id))
    }
}
