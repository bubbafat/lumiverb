import SwiftUI
import LumiverbKit

@MainActor
class iOSAppState: ObservableObject {
    @Published var isAuthenticated = false
    @Published var isConnecting = false
    @Published var connectionError: String?
    @Published var currentUser: CurrentUser?
    @Published var libraries: [Library] = []
    /// The server of the session now open.
    @Published var serverURL: String = ""
    /// What the sign-in screen offers: the demo, then servers signed in to.
    @Published private(set) var servers: SavedServers

    private(set) var client: APIClient?
    private(set) var authManager: AuthManager?
    private var triedLastSession = false

    /// Trying the demo: a session that may only read (`CurrentUser.demo`).
    var isDemo: Bool { currentUser?.demo == true }

    init() {
        servers = SavedServers.load(from: .standard)
        servers.save(to: .standard)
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
        let auth = AuthManager(client: client, tokenStore: KeychainHelper())
        return (client, auth)
    }

    private func use(_ client: APIClient, _ auth: AuthManager, for server: String) async {
        await auth.setSessionEndedHandler { [weak self, weak auth] in
            guard let auth else { return }
            await self?.sessionEnded(auth)
        }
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
        guard let server = servers.lastUsed,
              case let (client, auth)? = connection(to: server) else { return }
        isConnecting = true
        if await auth.restoreSession() {
            await use(client, auth, for: server)
            await fetchUserAndLibraries()
        }
        isConnecting = false
    }

    /// Sign in with a password. `server` joins the list only once the
    /// sign-in works.
    func login(server: String, email: String, password: String) async {
        await connect(to: server) { auth in
            try await auth.login(email: email, password: password)
        }
    }

    /// Try the demo as its viewer, with no password.
    func tryTheDemo() async {
        await connect(to: SavedServers.demo, asDemo: true) { auth in
            try await auth.loginAsDemo()
        }
    }

    private func connect(to server: String, asDemo: Bool = false,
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
            connectionError = Self.message(for: error, asDemo: asDemo)
            return
        }
        servers.signedIn(to: server)
        servers.save(to: .standard)
        await use(client, auth, for: server)
        await fetchUserAndLibraries()
    }

    func removeServer(_ server: String) {
        servers.remove(server)
        servers.save(to: .standard)
        if let url = URL(string: server) {
            try? KeychainHelper().delete(key: AuthManager.tokenKey(for: url))
        }
    }

    /// Back to the sign-in screen at once. The server is told in the
    /// background, and isn't waited for (`AuthManager.logout`).
    func logout() async {
        let auth = authManager
        endSession(message: nil)
        await auth?.logout()
    }

    /// The server won't renew the session: past its 7 days, signed out
    /// elsewhere, or a demo that was turned off.
    private func sessionEnded(_ auth: AuthManager) {
        guard auth === authManager else { return }
        endSession(message: serverURL == SavedServers.demo
                   ? "Your demo session has ended."
                   : "Your session has ended. Please sign in again.")
    }

    private func endSession(message: String?) {
        isAuthenticated = false
        currentUser = nil
        libraries = []
        client = nil
        authManager = nil
        connectionError = message
        // Another person, or another server, may sign in next.
        IOSThumbnailDiskCache().removeAll()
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
        default:
            return "Login failed"
        }
    }

    private func fetchUserAndLibraries() async {
        guard let client else { return }
        do {
            let user: CurrentUser = try await client.get("/v1/me")
            let libs: LibraryListResponse = try await client.get("/v1/libraries")
            currentUser = user
            libraries = libs
            isAuthenticated = true
            connectionError = nil
        } catch {
            let firstError = error
            if let authManager, await authManager.refresh() {
                do {
                    let user: CurrentUser = try await client.get("/v1/me")
                    let libs: LibraryListResponse = try await client.get("/v1/libraries")
                    currentUser = user
                    libraries = libs
                    isAuthenticated = true
                } catch {
                    connectionError = "After refresh: \(error)"
                }
            } else if authManager != nil {
                connectionError = "First attempt: \(firstError)"
            }
            // authManager nil: the session ended, and said so (sessionEnded).
        }
    }
}
