import Foundation

/// How much of a file goes in one request: about `aim` seconds' worth at the speed they're going now. The server
/// counts a piece once all of it is there, so one cut short (a dropped signal, the app closed) is sent again from
/// its start. On a weak signal they're small, and little is lost; on Wi-Fi they're big, and nothing waits for answers.
public actor PieceSize {
    public static let first = 256 * 1024
    public static let smallest = 64 * 1024
    public static let biggest = 4 * 1024 * 1024
    static let aim = 4.0

    public private(set) var bytes = PieceSize.first

    public init() {}

    /// A file's last piece is whatever was left of it, and says too little when that's small.
    public func sent(_ count: Int, in seconds: Double) {
        guard count >= bytes || seconds > Self.aim else { return }
        let fits = Double(count) / max(seconds, 0.001) * Self.aim
        bytes = Int(min(max(fits, Double(Self.smallest)), Double(min(bytes * 4, Self.biggest))))
    }

    /// One didn't get there, or the phone is on another network: what was learned says nothing now.
    public func startOver() {
        bytes = min(bytes, Self.first)
    }
}
