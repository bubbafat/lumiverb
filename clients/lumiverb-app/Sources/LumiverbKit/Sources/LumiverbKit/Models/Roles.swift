import Foundation

/// What a person may change: their role on the account, and on each library
/// where they were given another (the web app's `roleOn` and `editsIt`).
/// The server decides; this only leaves out buttons it would refuse.
public struct Roles: Sendable {
    public let account: String?
    public let libraries: [Library]

    public init(account: String?, libraries: [Library]) {
        self.account = account
        self.libraries = libraries
    }

    /// An editor or admin of the account: may make projects and add to their own.
    public var editsAccount: Bool { Self.edits(account) }

    /// An admin of the account: may make their own projects public.
    public var administersAccount: Bool { account == "admin" }

    /// An editor or admin of that library: may move its clips to the trash.
    public func edits(library id: String) -> Bool {
        Self.edits(role(on: id))
    }

    /// An admin of that library: may see who has access to it.
    public func administers(library id: String) -> Bool { role(on: id) == "admin" }

    /// Their role on that library: "admin", "editor" or "viewer".
    public func role(on id: String) -> String? {
        libraries.first { $0.libraryId == id }?.role ?? account
    }

    /// An editor or admin of any library.
    public var editsSomeLibrary: Bool {
        libraries.contains { Self.edits($0.role ?? account) }
    }

    private static func edits(_ role: String?) -> Bool { role == "admin" || role == "editor" }
}
