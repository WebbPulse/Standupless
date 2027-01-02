package dev.standupless.api

import kotlinx.serialization.KSerializer
import kotlinx.serialization.Serializable
import kotlinx.serialization.SerializationException
import kotlinx.serialization.builtins.nullable
import kotlinx.serialization.descriptors.SerialDescriptor
import kotlinx.serialization.encoding.Decoder
import kotlinx.serialization.encoding.Encoder

/**
 * What a partial update does to one field.
 *
 * The API leaves a missing field as it is and clears a field that is `null`, so a nullable Kotlin
 * value could not say both.
 *
 * @param T the type of the field's value.
 */
@Serializable(with = ChangeSerializer::class)
public sealed interface Change<out T : Any> {
    /** Leaves the field as it is, by not sending it. */
    public data object Unchanged : Change<Nothing>

    /** Clears the field, by sending `null`. */
    public data object Clear : Change<Nothing>

    /**
     * Gives the field a value.
     *
     * @param T the type of the value.
     * @property value the new value.
     */
    public data class Set<T : Any>(public val value: T) : Change<T>
}

/**
 * Writes a [Change] as its value or `null`.
 *
 * [Change.Unchanged] has no JSON form. It has to be the property's default, which the client's JSON
 * settings leave out.
 *
 * @param T the type of the field's value.
 * @param valueSerializer writes the value.
 */
public class ChangeSerializer<T : Any>(valueSerializer: KSerializer<T>) : KSerializer<Change<T>> {
    private val nullableSerializer: KSerializer<T?> = valueSerializer.nullable

    /** The shape of the value, or `null`. */
    override val descriptor: SerialDescriptor = nullableSerializer.descriptor

    /**
     * Writes a change.
     *
     * @param encoder where to write it.
     * @param value the change.
     * @throws SerializationException when the change is [Change.Unchanged].
     */
    override fun serialize(encoder: Encoder, value: Change<T>) {
        val content =
            when (value) {
                Change.Unchanged -> throw SerializationException("An unchanged field is not sent")
                Change.Clear -> null
                is Change.Set -> value.value
            }
        nullableSerializer.serialize(encoder, content)
    }

    /**
     * Reads a change, where `null` clears the field.
     *
     * @param decoder where to read it from.
     * @return the change.
     */
    override fun deserialize(decoder: Decoder): Change<T> {
        val content = nullableSerializer.deserialize(decoder)
        return if (content == null) Change.Clear else Change.Set(content)
    }
}
