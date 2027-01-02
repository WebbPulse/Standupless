import Foundation
import OpenAPIRuntime
import StanduplessAPI

/// Why something could not be loaded, without the request or answer that failed.
public enum LoadFailure: Equatable, Sendable {
    /// The server could not be reached.
    case unreachable

    /// The server was reached and did not give a usable answer.
    case unexpected

    /// Sorts an error from the API client.
    ///
    /// - Parameter error: The error. Nothing of it is kept, since it can hold a token.
    init(_ error: any Error) {
        let cause = (error as? ClientError)?.underlyingError ?? error
        switch cause {
        case is URLError, RefreshError.noAnswer:
            self = .unreachable
        default:
            self = .unexpected
        }
    }

    /// What to tell the person.
    public var message: String {
        switch self {
        case .unreachable:
            "Standupless could not be reached. Check your connection and try again."
        case .unexpected:
            "Something went wrong on our side. Try again."
        }
    }
}
