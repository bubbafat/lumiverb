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

    /// Where a server that didn't answer over `https://` may answer without encryption: the same address with
    /// `http://`, and Lumiverb's own port when none was typed. Only for a server at home or on Tailscale, never one
    /// on the internet: a password would cross it for anyone to read.
    static func withoutEncryption(_ server: String) -> [String] {
        guard var parts = URLComponents(string: server), parts.scheme == "https",
              let host = parts.host, isAtHome(host) else { return [] }
        parts.scheme = "http"
        let same = parts.string
        guard parts.port == nil else { return [same].compactMap { $0 } }
        parts.port = 6464
        return [same, parts.string].compactMap { $0 }
    }

    /// The first of those where Lumiverb answers. `answers` asks it for its version, which sends nothing private.
    public static func plainAddress(
        insteadOf server: String, after error: Error, answers: (String) async -> Bool
    ) async -> String? {
        switch error as? APIError {
        case .networkError, .notLumiverb: break
        default: return nil // it answered: the address is right
        }
        for address in withoutEncryption(server) where await answers(address) { return address }
        return nil
    }

    /// A name with no dots, one ending in `.local` or `.ts.net` (Tailscale), or a private number.
    private static func isAtHome(_ host: String) -> Bool {
        let host = host.trimmingCharacters(in: CharacterSet(charactersIn: "[]")).lowercased()
        if host.contains(":") { // IPv6: private (fc00::/7) or link-local (fe80::/10)
            return ["fc", "fd", "fe8", "fe9", "fea", "feb"].contains { host.hasPrefix($0) } || host == "::1"
        }
        if !host.contains(".") { return true }
        if host.hasSuffix(".local") || host.hasSuffix(".ts.net") { return true }
        let numbers = host.split(separator: ".", omittingEmptySubsequences: false).map { UInt8($0) }
        guard numbers.count == 4, let a = numbers[0], let b = numbers[1], numbers[2] != nil, numbers[3] != nil else {
            return false
        }
        switch (a, b) {
        case (10, _), (127, _), (192, 168), (169, 254), (172, 16...31), (100, 64...127): return true
        default: return false
        }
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
