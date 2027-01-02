package dev.standupless.core.environment

/**
 * The hosted environments a build can target.
 *
 * @property id the lowercase name, which is also the product flavor's name.
 */
public enum class EnvironmentName(public val id: String) {
    /** The live service. */
    PRODUCTION("production"),

    /** The pre-production service. */
    STAGING("staging"),
    ;

    /** Looks environments up by id. */
    public companion object {
        /**
         * Finds the environment with the given id.
         *
         * @param id the exact lowercase id.
         * @return the matching environment.
         * @throws IllegalArgumentException when no environment has that id.
         */
        public fun fromId(id: String): EnvironmentName =
            requireNotNull(entries.find { name -> name.id == id }) { "Unknown environment: $id" }
    }
}
