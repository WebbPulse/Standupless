package dev.standupless.core.navigation

import dev.standupless.api.model.WorkspaceRead
import dev.standupless.api.model.WorkspaceReadAuthPolicyReason

/**
 * A workspace that the account belongs to.
 *
 * @property id the workspace's id.
 * @property slug names the workspace in web addresses.
 * @property name the workspace's name.
 * @property block why it refuses this sign-in, or `null` when it does not.
 * @property hasInitiatives whether it uses initiatives.
 * @property hasDocuments whether it uses documents.
 */
public data class Workspace(
    val id: String,
    val slug: String,
    val name: String,
    val block: WorkspaceBlock? = null,
    val hasInitiatives: Boolean = true,
    val hasDocuments: Boolean = true,
)

/** What a workspace asks of a sign-in that it refuses. */
public enum class WorkspaceBlock {
    /** The account needs two-factor sign-in. */
    TWO_FACTOR,

    /** The person has to come through the workspace's single sign-on. */
    SINGLE_SIGN_ON,

    /** The person has to sign in another way. */
    SIGN_IN_METHOD,
}

/**
 * Picks out what the app shows of a workspace.
 *
 * @return the workspace.
 */
internal fun WorkspaceRead.toWorkspace(): Workspace = Workspace(
    id = id,
    slug = slug,
    name = name,
    block = if (authPolicyBlocked) blockFor(authPolicyReason) else null,
    hasInitiatives = features?.initiatives ?: true,
    hasDocuments = features?.documents ?: true,
)

/**
 * Chooses the workspace to open when the person has not chosen one.
 *
 * @param lastId the one that was open last on this device, if any.
 * @return the last one, or else the first that accepts the sign-in, or else the first.
 */
internal fun List<Workspace>.preferred(lastId: String?): Workspace? =
    find { it.id == lastId } ?: find { it.block == null } ?: firstOrNull()

/**
 * Reads why a workspace refuses a sign-in.
 *
 * @param reason the API's reason, which may be one that the app does not know.
 * @return the reason to show.
 */
private fun blockFor(reason: WorkspaceReadAuthPolicyReason?): WorkspaceBlock = when (reason) {
    WorkspaceReadAuthPolicyReason.TWO_FACTOR -> WorkspaceBlock.TWO_FACTOR
    WorkspaceReadAuthPolicyReason.SSO -> WorkspaceBlock.SINGLE_SIGN_ON
    else -> WorkspaceBlock.SIGN_IN_METHOD
}
