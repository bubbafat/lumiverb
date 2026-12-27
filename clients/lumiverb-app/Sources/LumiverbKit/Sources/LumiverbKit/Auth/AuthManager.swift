import Foundation

// MARK: - JWT token types

struct LoginRequest: Encodable {
    let email: String
    let password: String
}

/// Server returns: `{access_token, token_type, expires_in}`.
/// The access token doubles as the refresh token (within its refresh window).
struct LoginResponse: Decodable {
    let accessToken: String
    let tokenType: String
    let expiresIn: Int
}

struct RefreshResponse: Decodable {
    let accessToken: String
    let tokenType: String
    let expiresIn: Int
}

// MARK: - Auth manager

/// Manages authentication state: login, token refresh, and persistence
/// via a swappable `TokenStore` (defaults to `FileTokenStore`).
///
/// The Lumiverb API uses a single JWT that serves as both access and refresh
/// token. The JWT has an `exp` (access expiry, ~1 hour) and a `refresh_exp`
/// (refresh window, ~7 days). To refresh, send the expired JWT in the
/// Authorization header to `POST /v1/auth/refresh`.
///
/// Each server's token is kept under its own key (`tokenKey(for:)`), so a
/// token is only ever sent to the server it came from.
public actor AuthManager {
    private let client: APIClient
    private let tokenStore: any TokenStore

    /// Where this server's token is kept in `tokenStore`.
    public nonisolated let tokenKey: String

    /// The one key every server's token shared before each had its own.
    /// A token found there may have come from another server than the one
    /// now chosen, so it's dropped, never sent (`restoreSession`).
    public static let legacyTokenKey = "accessToken"

    /// How long a sign-out waits for the server before giving up.
    static let signOutTimeout: TimeInterval = 5

    /// The key a server's token is kept under.
    public static func tokenKey(for serverURL: URL) -> String {
        "accessToken@" + serverURL.absoluteString
    }

    /// Called when the server won't renew the session (see `performRefresh`).
    private var sessionEndedHandler: (@Sendable (AuthManager) async -> Void)?

    /// In-memory copy of the persisted token, populated on login,
    /// restoreSession, and refresh. The legacy macOS keychain used to
    /// prompt the user (per item, per access) for any read or
    /// modification when the calling binary wasn't on the item's
    /// trusted-apps list — dev builds compiled with
    /// `CODE_SIGNING_ALLOWED=NO` are never on that list because each
    /// rebuild rotates the binary identity. We've since switched the
    /// default `tokenStore` to `FileTokenStore`, which writes to
    /// `~/Library/Application Support/io.lumiverb.app/credentials.json`
    /// (mode 0600) and never prompts. Caching here is still useful as
    /// a fast path that avoids re-reading the file on every refresh.
    private var cachedToken: String?

    /// In-flight refresh task. Multiple 401s coalesce into a single refresh
    /// call — the server revokes the old token on refresh, so concurrent
    /// refreshes would each revoke the previous result, causing a cascade.
    private var refreshTask: Task<Bool, Never>?

    /// `onSessionEnded` is called, with this manager, once the token is
    /// forgotten because the server won't renew the session: past its
    /// refresh window, signed out elsewhere, or a demo that was turned off.
    /// Not for a sign-out, nor when the server can't be reached.
    public init(client: APIClient, tokenStore: any TokenStore = FileTokenStore(),
                onSessionEnded: (@Sendable (AuthManager) async -> Void)? = nil) {
        self.client = client
        self.tokenStore = tokenStore
        self.tokenKey = Self.tokenKey(for: client.baseURL)
        self.sessionEndedHandler = onSessionEnded

        // Wire up auto-refresh: when APIClient gets a 401, it calls this
        let authManager = self
        Task {
            await client.setRefreshHandler {
                await authManager.refresh()
            }
        }
    }

    /// Attempt login with email and password. On success, stores the token
    /// and configures the API client. The password is sent only once the app
    /// and the server are known to work together.
    public func login(email: String, password: String) async throws {
        try await client.checkVersions()
        let body = LoginRequest(email: email, password: password)

        let response: LoginResponse = try await client.postUnauthenticated(
            "/v1/auth/login", body: body
        )
        try await accept(response.accessToken)
    }

    /// Try a demo server as its viewer, with no password
    /// (`POST /v1/auth/demo`, src/server/demo.py): a session that may only
    /// read, which `/v1/me` marks `demo`. A server without a demo, or whose
    /// demo is off, answers 404 (`APIError.serverError`).
    public func loginAsDemo() async throws {
        try await client.checkVersions()
        let response: LoginResponse = try await client.postUnauthenticated("/v1/auth/demo")
        try await accept(response.accessToken)
    }

    private func accept(_ token: String) async throws {
        await client.setAccessToken(token)
        try tokenStore.save(key: tokenKey, value: token)
        cachedToken = token
    }

    /// "Don't ask again until I sign out": the session goes on with a new token, which the server doesn't ask for the
    /// password (`POST /v1/me/password/remember`). Throws `APIError.wrongPassword` for another's.
    public func rememberPassword(_ password: String) async throws {
        struct Asked: Encodable, Sendable { let currentPassword: String }
        let response: RefreshResponse = try await client.post(
            "/v1/me/password/remember", body: Asked(currentPassword: password))
        guard cachedToken != nil else {
            // Signed out meanwhile: this one goes too.
            try? await client.signOut(token: response.accessToken, timeout: Self.signOutTimeout)
            return
        }
        // The old one is over, so this is the session even if the phone won't keep it for the next launch.
        cachedToken = response.accessToken
        try? tokenStore.save(key: tokenKey, value: response.accessToken)
        await client.setAccessToken(response.accessToken)
    }

    /// Replaces the `onSessionEnded` given to `init`.
    public func setSessionEndedHandler(_ handler: @escaping @Sendable (AuthManager) async -> Void) {
        sessionEndedHandler = handler
    }

    /// Refresh the access token by sending the current (possibly expired) JWT.
    /// Returns `true` if refresh succeeded, `false` if re-login is needed.
    ///
    /// Serialized: if a refresh is already in flight, subsequent calls wait
    /// for it instead of starting a new one. This prevents the server from
    /// revoking a just-issued token when multiple 401s trigger concurrent
    /// refresh attempts.
    public func refresh() async -> Bool {
        // If a refresh is already in flight, wait for it
        if let existing = refreshTask {
            return await existing.value
        }

        let task = Task { [weak self] () -> Bool in
            guard let self else { return false }
            return await self.performRefresh()
        }
        refreshTask = task
        let result = await task.value
        refreshTask = nil
        return result
    }

    private func performRefresh() async -> Bool {
        // Prefer the in-memory cache. Fall back to a one-shot keychain read if
        // refresh ever fires before restoreSession ran (defensive — the
        // observed app flow always restores first, so this fallback should
        // not normally execute).
        let currentToken: String
        if let cached = cachedToken {
            currentToken = cached
        } else if let read = try? tokenStore.read(key: tokenKey) {
            cachedToken = read
            currentToken = read
        } else {
            return false
        }

        do {
            // Send the expired token directly to the refresh endpoint without
            // overwriting the client's accessToken — other requests may be
            // using a valid token that we'd clobber.
            let response: RefreshResponse = try await client.postWithToken(
                "/v1/auth/refresh",
                token: currentToken
            )
            guard cachedToken == currentToken else {
                // Signed out, or signed in anew, while the refresh was out.
                // The new token belongs to that ended session: never keep
                // it, and end it on the server too.
                let client = self.client
                let stale = response.accessToken
                Task { try? await client.signOut(token: stale, timeout: Self.signOutTimeout) }
                return false
            }
            // Kept before the next wait (on the client), so a sign-out that
            // comes in during it finds this token, and ends it.
            try tokenStore.save(key: tokenKey, value: response.accessToken)
            cachedToken = response.accessToken
            await client.setAccessToken(response.accessToken)
            if cachedToken != response.accessToken {
                // A sign-out (or sign-in) came in during that wait: the client
                // follows it, not this token.
                await client.setAccessToken(cachedToken)
            }
            return true
        } catch APIError.unauthorized {
            // The server won't renew it, so the session is over, unless a
            // sign-out or a new sign-in replaced the token meanwhile.
            if cachedToken == currentToken {
                await endSession()
            }
            return false
        } catch {
            // Offline, or a server error: the session may still be good later.
            return false
        }
    }

    private func endSession() async {
        await client.setAccessToken(nil)
        cachedToken = nil
        try? tokenStore.delete(key: tokenKey)
        if let sessionEndedHandler {
            await sessionEndedHandler(self)
        }
    }

    /// Restore a previous session from the token store. Returns `true` if a token
    /// was found and set on the client.
    public func restoreSession() async -> Bool {
        try? tokenStore.delete(key: Self.legacyTokenKey)
        guard let token = try? tokenStore.read(key: tokenKey) else {
            return false
        }
        cachedToken = token
        await client.setAccessToken(token)
        return true
    }

    /// Sign out: forget this server's token here at once, then tell the
    /// server, so the token can't be used again (it would otherwise stay
    /// good for the rest of its refresh window). The returned task is that
    /// sign-out: it gives up after `signOutTimeout` seconds, its failure
    /// changes nothing here, and nobody needs to wait for it.
    @discardableResult
    public func logout() async -> Task<Void, Never>? {
        let token = cachedToken ?? (try? tokenStore.read(key: tokenKey))
        await client.setAccessToken(nil)
        cachedToken = nil
        try? tokenStore.delete(key: tokenKey)
        guard let token else { return nil }
        let client = self.client
        return Task {
            try? await client.signOut(token: token, timeout: Self.signOutTimeout)
        }
    }

    /// Whether we have a stored token (may be expired).
    public func hasStoredCredentials() -> Bool {
        if cachedToken != nil { return true }
        return (try? tokenStore.read(key: tokenKey)) != nil
    }
}
