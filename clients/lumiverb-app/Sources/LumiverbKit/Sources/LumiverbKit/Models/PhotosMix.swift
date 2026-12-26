import Foundation

/// Which libraries the iPhone's Photos shows together: all of them, but those
/// left out on this phone. A library shared later is in it.
public struct PhotosMix: Equatable, Sendable {
    private static let key = "librariesLeftOut"
    private var leftOut: Set<String>

    public init(leftOut: Set<String> = []) { self.leftOut = leftOut }

    public static func saved(in defaults: UserDefaults = .standard) -> PhotosMix {
        PhotosMix(leftOut: Set(defaults.stringArray(forKey: key) ?? []))
    }

    public func save(in defaults: UserDefaults = .standard) {
        defaults.set(leftOut.sorted(), forKey: Self.key)
    }

    /// Those it shows. Never none: with the last one shown gone (deleted, or
    /// not shared any more), it's all of them again.
    public func shown(of libraries: [Library]) -> [Library] {
        let shown = libraries.filter { !leftOut.contains($0.libraryId) }
        return shown.isEmpty ? libraries : shown
    }

    /// The ids to ask the server for; nil when it's every library.
    public func only(of libraries: [Library]) -> [String]? {
        let shown = shown(of: libraries)
        return shown.count == libraries.count ? nil : shown.map(\.libraryId)
    }

    public func shows(_ id: String, of libraries: [Library]) -> Bool {
        shown(of: libraries).contains { $0.libraryId == id }
    }

    /// Show a library, or leave it out. The last one shown stays.
    public mutating func show(_ id: String, _ isShown: Bool, of libraries: [Library]) {
        let shown = Set(shown(of: libraries).map(\.libraryId))
        let wanted = isShown ? shown.union([id]) : shown.subtracting([id])
        guard !wanted.isEmpty else { return }
        // Another server's stay as they were.
        leftOut.subtract(libraries.map(\.libraryId))
        leftOut.formUnion(Set(libraries.map(\.libraryId)).subtracting(wanted))
    }
}
