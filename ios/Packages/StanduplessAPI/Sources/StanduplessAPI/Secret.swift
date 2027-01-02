/// A value that must never reach a log, an error or a description.
public struct Secret: Equatable, Sendable {
    /// The value itself. Use it only to send or store it.
    public let value: String

    /// Wraps a value.
    ///
    /// - Parameter value: The value to protect.
    public init(_ value: String) {
        self.value = value
    }
}

extension Secret: CustomStringConvertible, CustomDebugStringConvertible, CustomReflectable {
    /// A placeholder that says nothing about the value.
    public var description: String {
        "<secret>"
    }

    /// The same placeholder, which debug output and string interpolation of a container use.
    public var debugDescription: String {
        description
    }

    /// A mirror with no children, so that `dump` shows nothing either.
    public var customMirror: Mirror {
        Mirror(self, children: [:])
    }
}
