import Foundation

/// Which libraries the iPhone's Photos shows together: all of them, but those
/// left out on this phone, which can be every one. A library shared later is
/// in it.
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

    public func shown(of libraries: [Library]) -> [Library] {
        libraries.filter { shows($0.libraryId) }
    }

    /// The ids to ask the server for; nil when it's every library. Empty:
    /// there's nothing to ask for.
    public func only(of libraries: [Library]) -> [String]? {
        let shown = shown(of: libraries)
        return shown.count == libraries.count ? nil : shown.map(\.libraryId)
    }

    public func shows(_ id: String) -> Bool { !leftOut.contains(id) }

    /// Show a library, or leave it out.
    public mutating func show(_ id: String, _ isShown: Bool) {
        if isShown { leftOut.remove(id) } else { leftOut.insert(id) }
    }

    /// Show every one of these. Another server's stay as they were.
    public mutating func showAll(_ libraries: [Library]) {
        leftOut.subtract(libraries.map(\.libraryId))
    }
}
