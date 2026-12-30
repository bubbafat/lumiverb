import SwiftUI
import LumiverbKit

@MainActor
class iOSAppState: ObservableObject {
    @Published var isAuthenticated = false
    /// At launch, with a session kept from last time: it is being opened, and
    /// the opening screen shows (`OpeningView`). Until it is, the app doesn't
    /// know whether anyone is signed in, and the sign-in form would be saying
    /// that nobody is. False from the start when no session is kept, so
    /// someone signed out sees the form at once.
    @Published private(set) var isOpeningLastSession = false
    @Published var isConnecting = false
    @Published var connectionError: String? {
        didSet { (connectionLinks, canTryAgain, plainServer) = ([], false, nil) }
    }
    /// What to do about `connectionError`, under it.
    @Published private(set) var connectionLinks: [ErrorLink] = []
    /// The last session is still kept, and only couldn't be opened: no password needed to try it again. Not when it's
    /// the app that needs the update: that starts it afresh.
    @Published private(set) var canTryAgain = false
    private var appTooOld = false
    /// The server that couldn't be reached over `https://` answers here, without encryption: offered, never taken by
    /// itself, as a password would go there.
    @Published private(set) var plainServer: String?
    @Published var currentUser: CurrentUser?
    @Published var libraries: [Library] = []
    /// The server of the session now open.
    @Published var serverURL: String = ""
    /// What the sign-in screen offers: the demo, then servers signed in to.
    @Published private(set) var servers: SavedServers

    private(set) var client: APIClient?
    private(set) var authManager: AuthManager?
    private var triedLastSession = false
    /// Which try at the last session is the current one. One that was
    /// stopped (`stopOpening`) may still be answered: that answer is dropped.
    private var opening = 0

    /// Trying the demo: a session that may only read (`CurrentUser.demo`).
    var isDemo: Bool { currentUser?.demo == true }

    init() {
        servers = SavedServers.load(from: .standard)
        servers.save(to: .standard)
        // The token every server shared before each had its own. It may
        // belong to any server, so it's never sent anywhere.
        try? KeychainHelper().delete(key: AuthManager.legacyTokenKey)
        if let server = servers.lastUsed, let url = URL(string: server) {
            isOpeningLastSession = (try? KeychainHelper().read(key: AuthManager.tokenKey(for: url))) != nil
        }
    }

    /// The server whose session is being opened, as the opening screen names it.
    var openingServer: String? {
        servers.lastUsed.map { URL(string: $0)?.host ?? $0 }
    }

    /// Leave the opening screen for the sign-in form: the server is slow to
    /// answer, or isn't the one wanted now. Whatever it answers from here on
    /// is dropped. The session is kept, and "Try again" opens it.
    func stopOpening() {
        guard isOpeningLastSession else { return }
        opening += 1
        client = nil
        authManager = nil
        isOpeningLastSession = false
        isConnecting = false
        connectionError = "Stopped before \(openingServer ?? "the server") answered."
        canTryAgain = true
    }

    /// A client for `server` whose token is that server's own: a token is
    /// only ever sent to the server it came from.
    private func connection(to server: String) -> (APIClient, AuthManager)? {
        guard let url = URL(string: server) else { return nil }
        let client = APIClient(baseURL: url)
        // iOS uses the data-protection keychain (the default on iOS),
        // which never prompts and is the right home for credentials.
        // The macOS app's default `FileTokenStore` is needed only
        // because the legacy macOS keychain prompts for ad-hoc dev
        // builds.
        let auth = AuthManager(client: client, tokenStore: KeychainHelper()) { [weak self] auth in
            await self?.sessionEnded(auth)
        }
        return (client, auth)
    }

    private func use(_ client: APIClient, _ auth: AuthManager, for server: String) {
        self.client = client
        self.authManager = auth
        self.serverURL = server
    }

    /// At launch, open the session of the server last signed in to, if
    /// its token is still here. Sends nothing when there's no token, so a
    /// fresh install sends nothing to the demo until it's chosen.
    func restoreLastSession() async {
        guard !triedLastSession else { return }
        triedLastSession = true
        opening += 1
        let mine = opening
        guard let server = servers.lastUsed,
              case let (client, auth)? = connection(to: server) else {
            isOpeningLastSession = false
            return
        }
        isConnecting = true
        if await auth.restoreSession() {
            use(client, auth, for: server)
            do {
                try await client.checkVersions()
                if mine == opening { await fetchUserAndLibraries() }
            } catch {
                if mine == opening { say(error, Self.openingMessage(for: error), about: server) }
            }
            // Stopped meanwhile: the form is in use, and none of this is its.
            guard mine == opening else { return }
            canTryAgain = !isAuthenticated && authManager === auth && !appTooOld
        }
        isConnecting = false
        isOpeningLastSession = false
    }

    func tryAgain() async {
        triedLastSession = false
        connectionError = nil
        await restoreLastSession()
    }

    /// The server or the app may have been updated while the app was away. When they no longer work together, back to
    /// the sign-in screen, which says which one needs an update and where other servers are. Nobody is signed out: the
    /// session opens again after the update.
    func checkVersions() async {
        guard let client, let server = try? await client.serverAPI(), client === self.client,
              let problem = server.problem else { return }
        endSession(message: nil, keepsDownloads: true)
        say(problem, about: serverURL)
        canTryAgain = !appTooOld
    }

    private func say(_ error: Error, _ message: String? = nil, about server: String) {
        connectionError = message ?? error.localizedDescription
        appTooOld = error as? APIError == .appTooOld
        connectionLinks = (error as? APIError)?.links(server: URL(string: server)) ?? []
    }

    /// Sign in with a password. `server` joins the list only once the
    /// session works: signed in, and its libraries read.
    /// `hasNoScheme`: they typed no `https://`, so when that doesn't answer, `http://` may be what they meant.
    func login(server: String, email: String, password: String, hasNoScheme: Bool = false) async {
        await connect(to: server, mayBePlain: hasNoScheme) { auth in
            try await auth.login(email: email, password: password)
        }
    }

    /// Try the demo as its viewer, with no password.
    func tryTheDemo() async {
        await connect(to: SavedServers.demo, asDemo: true) { auth in
            try await auth.loginAsDemo()
        }
    }

    private func connect(to server: String, asDemo: Bool = false, mayBePlain: Bool = false,
                         signIn: (AuthManager) async throws -> Void) async {
        guard case let (client, auth)? = connection(to: server) else {
            connectionError = "That doesn't look like a server address."
            return
        }
        isConnecting = true
        connectionError = nil
        defer { isConnecting = false }

        do {
            try await signIn(auth)
        } catch {
            say(error, Self.message(for: error, asDemo: asDemo), about: server)
            guard mayBePlain else { return }
            let plain = await SavedServers.plainAddress(insteadOf: server, after: error) { address in
                guard let url = URL(string: address) else { return false }
                return await APIClient(baseURL: url).answers(within: 5)
            }
            if let plain, connectionError != nil { // else another server was picked meanwhile
                connectionError = "Can't connect with https there, but Lumiverb answers without encryption."
                connectionLinks = [ErrorLink.encryptionHelp]
                plainServer = plain
            }
            return
        }
        use(client, auth, for: server)
        await fetchUserAndLibraries()
        if isAuthenticated {
            servers.signedIn(to: server)
            servers.save(to: .standard)
        } else if authManager === auth {
            // Signed in, but the session doesn't work: don't keep a token
            // nobody can sign out of from here.
            let (error, links) = (connectionError, connectionLinks)
            await auth.logout()
            endSession(message: error)
            connectionLinks = links
        }
    }

    /// Off the list, and signed out of it if a token for it is still here
    /// (only when the app couldn't reach it at launch).
    func removeServer(_ server: String) async {
        servers.remove(server)
        servers.save(to: .standard)
        if case let (_, auth)? = connection(to: server) {
            await auth.logout()
            Self.clearDownloads()
        }
    }

    /// Back to the sign-in screen at once. The token is forgotten first; the
    /// server is told in the background, and isn't waited for
    /// (`AuthManager.logout`).
    func logout() async {
        let auth = authManager
        await auth?.logout()
        endSession(message: nil)
    }

    /// The server won't renew the session: past its 7 days, signed out
    /// elsewhere, or a demo that was turned off.
    private func sessionEnded(_ auth: AuthManager) {
        guard auth === authManager else { return }
        endSession(message: serverURL == SavedServers.demo
                   ? "Your demo session has ended."
                   : "Your session has ended. Please sign in again.")
    }

    private func endSession(message: String?, keepsDownloads: Bool = false) {
        isAuthenticated = false
        currentUser = nil
        libraries = []
        client = nil
        authManager = nil
        connectionError = message
        // Another person, or another server, may sign in next.
        if !keepsDownloads { Self.clearDownloads() }
    }

    /// Every copy of the server's pictures and answers kept on this device.
    static func clearDownloads() {
        IOSThumbnailDiskCache().removeAll()
        KeptDownloads.removeAll()
    }

    private static func message(for error: Error, asDemo: Bool) -> String {
        guard let error = error as? APIError else { return error.localizedDescription }
        switch error {
        case .serverError(404, _) where asDemo:
            return "The demo isn't available right now."
        case .unauthorized:
            return "Invalid email or password"
        case .serverError(_, let message):
            return message
        case .networkError(let message):
            return "Connection failed: \(message)"
        case .appTooOld, .serverTooOld, .notUnderstood, .notLumiverb:
            return error.localizedDescription
        default:
            return "Login failed"
        }
    }

    /// Signed in, but the server's own answers didn't come (it's off, or this
    /// phone is on another network).
    private static func openingMessage(for error: Error) -> String {
        switch error as? APIError {
        case .networkError(let message), .serverError(_, let message):
            return message
        case .appTooOld, .serverTooOld, .notUnderstood, .notLumiverb:
            return error.localizedDescription
        default:
            return "The server didn't answer as expected. Try again, or sign in again."
        }
    }

    /// Give a library another name, for its editors and admins.
    func renameLibrary(_ id: String, to name: String) async throws {
        guard let client else { throw APIError.noToken }
        let _: Library = try await client.patch("/v1/libraries/\(id)", body: LibraryUpdateRequest(name: name))
        let libs: LibraryListResponse = try await client.get("/v1/libraries")
        libraries = libs.wrappedValue
    }

    /// The libraries as they are now: one deleted since goes, one shared since
    /// comes. They stay as they were when the server doesn't answer.
    func reloadLibraries() async {
        guard let client else { return }
        let libs: LibraryListResponse? = try? await client.get("/v1/libraries")
        guard let libs, client === self.client, libs.wrappedValue != libraries else { return }
        libraries = libs.wrappedValue
    }

    private func fetchUserAndLibraries() async {
        guard let client else { return }
        do {
            let user: CurrentUser = try await client.get("/v1/me")
            let libs: LibraryListResponse = try await client.get("/v1/libraries")
            // Stopped, or another server signed in to, while these were on their way.
            guard client === self.client else { return }
            currentUser = user
            libraries = libs.wrappedValue
            isAuthenticated = true
            connectionError = nil
        } catch {
            guard client === self.client else { return }
            let firstError = error
            if let authManager, await authManager.refresh() {
                do {
                    let user: CurrentUser = try await client.get("/v1/me")
                    let libs: LibraryListResponse = try await client.get("/v1/libraries")
                    guard client === self.client else { return }
                    currentUser = user
                    libraries = libs.wrappedValue
                    isAuthenticated = true
                } catch {
                    if client === self.client { say(error, Self.openingMessage(for: error), about: serverURL) }
                }
            } else if authManager != nil {
                say(firstError, Self.openingMessage(for: firstError), about: serverURL)
            }
            // authManager nil: the session ended, and said so (sessionEnded).
        }
    }
}
