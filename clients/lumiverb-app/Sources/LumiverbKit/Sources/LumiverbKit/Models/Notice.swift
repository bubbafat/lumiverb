import Foundation

/// One line saying what just happened, or didn't, with an Undo when there
/// is something to undo.
public struct Notice: Identifiable, Equatable, Sendable {
    public let id = UUID()
    public let text: String
    /// The clip to take back out of the trash.
    public let undoTrashOf: String?
    /// How long it stays (the web app's 8 seconds, 10 for a problem).
    public let seconds: Double
    /// Something went wrong: holding the notice copies it.
    public let isProblem: Bool

    public init(_ text: String, undoTrashOf: String? = nil, isProblem: Bool = false) {
        self.text = text
        self.undoTrashOf = undoTrashOf
        self.isProblem = isProblem
        self.seconds = isProblem ? 10 : 8
    }
}
