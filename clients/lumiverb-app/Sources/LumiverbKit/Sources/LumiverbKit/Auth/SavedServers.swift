import Foundation

/// The servers the iPhone app's sign-in offers: the Lumiverb demo, then each
/// server someone has signed in to. A server joins the list only once a
/// sign-in to it works, so a mistyped address is never kept, and the list
/// holds addresses only: passwords are never kept, and tokens live in the
/// Keychain, one per server (`AuthManager.tokenKey(for:)`).
public struct SavedServers: Equatable, Sendable {
    /// The public demo (try.lumiverb.io, docs/demo-server.md), where anyone
    /// may look around as its viewer. Always offered, never stored in `added`.
    public static let demo = "https://try.lumiverb.io"

    /// Servers signed in to, oldest first.
    public private(set) var added: [String]
    /// The server last signed in to, the demo included: the one offered,
    /// and resumed, at launch. Nil until the first sign-in, when the demo
    /// is offered.
    public private(set) var lastUsed: String?

    public init(added: [String] = [], lastUsed: String? = nil) {
        self.added = added
        self.lastUsed = lastUsed
    }

    static let addedKey = "servers"
    static let lastUsedKey = "lastServer"
    /// The one address the app kept before it kept a list.
    static let legacyKey = "serverURL"

    /// The list as `save` left it. The first time after an update from the
    /// app that kept one address, that address, which stays offered.
    public static func load(from defaults: UserDefaults) -> SavedServers {
        if let stored = defaults.stringArray(forKey: addedKey) {
            var added: [String] = []
            for server in stored.compactMap(normalize) where server != demo && !added.contains(server) {
                added.append(server)
            }
            var lastUsed = defaults.string(forKey: lastUsedKey).flatMap(normalize)
            if let last = lastUsed, last != demo, !added.contains(last) {
                lastUsed = nil
            }
            return SavedServers(added: added, lastUsed: lastUsed)
        }
        guard let legacy = defaults.string(forKey: legacyKey).flatMap(normalize) else {
            return SavedServers()
        }
        return legacy == demo
            ? SavedServers(lastUsed: demo)
            : SavedServers(added: [legacy], lastUsed: legacy)
    }

    public func save(to defaults: UserDefaults) {
        defaults.set(added, forKey: Self.addedKey)
        if let lastUsed {
            defaults.set(lastUsed, forKey: Self.lastUsedKey)
        } else {
            defaults.removeObject(forKey: Self.lastUsedKey)
        }
        defaults.removeObject(forKey: Self.legacyKey)
    }

    /// A sign-in to `server` worked: it joins the list, unless it's the
    /// demo or already there, and is the one offered next time.
    public mutating func signedIn(to server: String) {
        guard let server = Self.normalize(server) else { return }
        if server != Self.demo && !added.contains(server) {
            added.append(server)
        }
        lastUsed = server
    }

    public mutating func remove(_ server: String) {
        added.removeAll { $0 == server }
        if lastUsed == server {
            lastUsed = nil
        }
    }

    /// A typed address as the list keeps it: `https://` added when no scheme
    /// is given; scheme and host in lower case; no default port, name or
    /// password, query, fragment or trailing slash. Nil unless it's http(s) with a host.
    public static func normalize(_ typed: String) -> String? {
        var text = typed.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return nil }
        if !text.contains("://") {
            text = "https://" + text
        }
        guard var parts = URLComponents(string: text),
              let scheme = parts.scheme?.lowercased(), scheme == "https" || scheme == "http",
              let host = parts.host, !host.isEmpty else {
            return nil
        }
        parts.scheme = scheme
        parts.host = host.lowercased()
        if (scheme == "https" && parts.port == 443) || (scheme == "http" && parts.port == 80) {
            parts.port = nil
        }
        parts.user = nil
        parts.password = nil
        parts.query = nil
        parts.fragment = nil
        while parts.path.hasSuffix("/") {
            parts.path.removeLast()
        }
        return parts.string
    }

    /// How the picker names a server: host, port and path, with `http://`
    /// in front of one that isn't encrypted.
    public static func label(for server: String) -> String {
        guard let parts = URLComponents(string: server), let host = parts.host else {
            return server
        }
        var label = host
        if let port = parts.port {
            label += ":\(port)"
        }
        label += parts.path
        return parts.scheme == "http" ? "http://" + label : label
    }
}
