import Foundation

/// What the server said about a session it was asked to refresh.
public enum RefreshAnswer: Equatable, Sendable {
    /// The session goes on with these tokens, and the one that was sent is used up.
    case renewed(accessToken: Secret, refreshToken: RefreshToken)

    /// The server said that the session is over.
    case ended
}

/// A refresh that did not settle whether the session goes on. None of these mean signed out.
public enum RefreshError: Error, Equatable {
    /// No answer arrived.
    case noAnswer(URLError.Code)

    /// The server failed while it was answering.
    case serverFailure(status: Int)

    /// The server accepted the token, but the answer had no usable tokens in it.
    case unusableAnswer

    /// The request was turned away for a reason that does not concern the session.
    case refused(status: Int)

    /// Whether the server may have used up the token that was sent.
    public var mayHaveUsedToken: Bool {
        switch self {
        case .noAnswer, .serverFailure, .unusableAnswer:
            true
        case .refused:
            false
        }
    }
}
