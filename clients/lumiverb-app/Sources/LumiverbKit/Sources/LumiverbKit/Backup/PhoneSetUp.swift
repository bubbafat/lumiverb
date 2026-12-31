import Foundation

/// Setting this phone up to back up to the server someone is signed in to.
public enum PhoneSetUp {
    public enum Problem: Error, Equatable, Sendable {
        /// The server has no address this phone can reach over HTTPS.
        case needsHTTPS
        case serverTooOld
        /// No library is chosen for phones there.
        case off
        /// Why nothing can arrive there now, in the server's own words.
        case server(String)
    }

    private struct Settings: Decodable {
        let libraryId: String?
        let problem: String?
    }

    private struct Network: Decodable {
        let httpsAddresses: [String]?
        let httpsPort: Int?
    }

    private struct NewPhone: Encodable {
        let name: String
        let currentPassword: String?
    }

    private struct PhoneWithKey: Decodable {
        let phoneId: String
        let key: String
    }

    /// Where the phone sends to: the address in use when that's HTTPS, else one of the server's HTTPS addresses that
    /// answers here. A phone's photos and its key never cross a network in the clear.
    static func address(for client: APIClient) async throws -> URL {
        let now = client.baseURL
        if now.scheme == "https" || isThisMachine(now) { return now }
        let network: Network? = try? await client.get("/v1/system/network")
        for url in candidates(now: now, addresses: network?.httpsAddresses ?? [], port: network?.httpsPort) {
            if await APIClient(baseURL: url).answers(within: 5) { return url }
        }
        throw Problem.needsHTTPS
    }

    /// The simulator, using a server on the same Mac: nothing crosses a network, and the server allows it too.
    static func isThisMachine(_ url: URL) -> Bool {
        ["localhost", "127.0.0.1", "::1"].contains(url.host?.lowercased() ?? "")
    }

    /// The name that works for this phone now comes first, then the server's own list.
    static func candidates(now: URL, addresses: [String], port: Int?) -> [URL] {
        guard !addresses.isEmpty else { return [] } // HTTPS is off there
        var same = URLComponents()
        (same.scheme, same.host, same.port) = ("https", now.host, port)
        var all: [URL] = []
        for url in [same.url].compactMap({ $0 }) + addresses.compactMap(URL.init(string:)) where !all.contains(url) {
            all.append(url)
        }
        return all
    }

    /// Whether a phone can be set up there now, asked before anyone is: throws the `Problem` when it can't. Where the
    /// phone sends to when it can.
    @discardableResult
    public static func check(_ client: APIClient) async throws -> URL {
        guard try await client.serverAPI().api >= AddedIn.phoneBackup else { throw Problem.serverTooOld }
        let there: Settings = try await client.get("/v1/phone-backup/settings")
        guard there.libraryId != nil else { throw Problem.off }
        if let problem = there.problem { throw Problem.server(problem) }
        return try await address(for: client)
    }

    /// `password`: the person's own, as this gives lasting access: `APIError.passwordNeeded` without one.
    public static func setUp(_ client: APIClient, name: String, password: String?) async throws -> BackupSetup {
        let server = try await check(client)
        let there = APIClient(baseURL: server, accessToken: await client.currentToken())
        let made: PhoneWithKey = try await there.postNoRetry(
            "/v1/phone-backup/phones", body: NewPhone(name: name, currentPassword: password))
        return BackupSetup(server: server, key: made.key, phoneId: made.phoneId)
    }

    /// Ends the phone's key at the server, when someone who may is signed in.
    public static func remove(_ phoneId: String, _ client: APIClient) async throws {
        try await client.delete("/v1/phone-backup/phones/\(phoneId)")
    }
}
