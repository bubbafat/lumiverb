import Foundation

/// The app and its server are often of different ages: people update their own server when they like, and the App Store
/// updates the app. Each has one whole number for what it can do, compared when the app connects
/// (docs/adr/026-app-and-server-versions.md).
public enum AppAPI {
    /// The server's API this app was written for (`API` in src/server/api/versions.py): said with every request, so a
    /// server that no longer works with it says so (`APIError.appTooOld`). Raised when the app starts to use something
    /// a newer number added; the app then looks at the server's number before it offers that.
    public static let number = 6
    /// The oldest server it works with. 0 is one from before servers had a number. Raised only when it must be, never
    /// past a server less than 12 months old.
    public static let oldestServer = 0

    static let header = "Lumiverb-Api"

    /// Every request starts here: who's asking, and the API this app was written for, so a server that no longer works
    /// with it says so.
    static func request(_ method: String, _ url: URL, token: String?) -> URLRequest {
        var request = URLRequest(url: url)
        request.httpMethod = method
        request.setValue("\(number)", forHTTPHeaderField: header)
        if let token { request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") }
        return request
    }
}

/// What a server says it can do, and the oldest app it works with: `GET /v1/server`, no sign-in.
public struct ServerAPI: Decodable, Equatable, Sendable {
    public let api: Int
    public let oldestApi: Int

    public init(api: Int, oldestApi: Int) {
        self.api = api
        self.oldestApi = oldestApi
    }

    /// A Lumiverb from before servers had a number.
    public static let beforeNumbers = ServerAPI(api: 0, oldestApi: 0)

    /// Which of the two needs an update before they work together, if one does.
    public var problem: APIError? {
        if oldestApi > AppAPI.number { return .appTooOld }
        if api < AppAPI.oldestServer { return .serverTooOld }
        return nil
    }
}

/// Something to do about an error, shown under its one sentence.
public struct ErrorLink: Equatable, Identifiable, Sendable {
    public let title: String
    public let url: URL
    public var id: String { title }

    /// The app's own page in the App Store, once it's there.
    static let appStore: URL? = nil
    static let versionsHelp = URL(string: "https://docs.lumiverb.io/updating.html#the-app-or-the-server-needs-an-update")!
    public static let encryptionHelp = ErrorLink(
        title: "Help", url: URL(string: "https://docs.lumiverb.io/network.html#https")!)
    static let reachHelp = URL(string: "https://docs.lumiverb.io/troubleshooting.html#a-phone-or-another-computer-cant-reach-lumiverb")!
    /// Beside something the server is too old for.
    public static let serverUpdateHelp = ErrorLink(title: "Help", url: versionsHelp)
    /// The server's own page where an admin turns phone backup on and chooses its library.
    public static func phoneBackupSettings(on server: URL) -> ErrorLink {
        ErrorLink(title: "Open its settings", url: server.appendingPathComponent("settings/phone-backup"))
    }
}

/// Servers' numbers the app looks at before it offers something: what each added (docs/cursor-api.md, Versions).
public enum AddedIn {
    /// Search by picture without a library: every one the person can see.
    static let picturesEverywhere = 2
    /// The people whose names are nearest what's typed, nearest first (`order=match`).
    static let namesNearest = 4
    /// Phone backup (`/v1/phone-backup`).
    static let phoneBackup = 6
}

extension APIError {
    /// What to do about it: an action first, then help. Empty for an error whose sentence says it all.
    public func links(server: URL?) -> [ErrorLink] {
        switch self {
        case .appTooOld:
            return [ErrorLink.appStore.map { ErrorLink(title: "Update in the App Store", url: $0) },
                    server.map { ErrorLink(title: "Use the web page", url: $0) },
                    ErrorLink(title: "Help", url: ErrorLink.versionsHelp)].compactMap { $0 }
        case .serverTooOld, .notUnderstood:
            return [ErrorLink(title: "Help", url: ErrorLink.versionsHelp)]
        case .notLumiverb:
            return [ErrorLink(title: "Help", url: ErrorLink.reachHelp)]
        default:
            return []
        }
    }
}

extension APIClient {
    /// Before a password is sent, so nobody types one into an app that can't use the server, and nothing but Lumiverb
    /// is sent one. Throws `APIError.appTooOld`, `.serverTooOld` or `.notLumiverb`, or that it can't be reached.
    @discardableResult
    public func checkVersions() async throws -> ServerAPI {
        let server = try await serverAPI()
        if let problem = server.problem { throw problem }
        return server
    }
}
