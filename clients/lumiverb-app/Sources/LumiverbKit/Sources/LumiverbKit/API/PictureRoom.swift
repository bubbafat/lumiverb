import Foundation

/// How much room a phone gives the pictures it keeps so they show faster:
/// chosen in Settings, on each device for itself, and kept through signing out.
public enum PictureRoom {
    public static let key = "picturesKeptMB"
    public static let usualMB = 200
    public static let choicesMB = [100, 200, 500, 1_000, 2_000, 5_000]

    /// The limit in bytes. Megabytes are counted as iOS counts them in its
    /// own Settings (1,000,000 bytes), so the size shown matches the limit.
    public static func bytes(in defaults: UserDefaults = .standard) -> Int {
        let chosen = defaults.integer(forKey: key)
        return (chosen > 0 ? chosen : usualMB) * 1_000_000
    }

    /// "200 MB", "1 GB": bytes as a person reads them.
    public static func said(_ bytes: Int) -> String {
        Int64(bytes).formatted(.byteCount(style: .file, spellsOutZero: false))
    }
}
