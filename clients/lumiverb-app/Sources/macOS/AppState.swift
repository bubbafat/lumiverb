import SwiftUI
import LumiverbKit

/// Shared observable state for the macOS app.
@MainActor
class AppState: ObservableObject {
    @Published var isAuthenticated = false
    @Published var isConnecting = false
    @Published var connectionError: String? {
        didSet { connectionLinks = [] }
    }
    /// What to do about `connectionError`, beside it.
    @Published private(set) var connectionLinks: [ErrorLink] = []
    @Published var currentUser: CurrentUser?
    @Published var libraries: [Library] = []
    @Published var serverURL: String = ""

    /// Library IDs the user has marked as favorites. Persists to
    /// UserDefaults. Surfaced in the menu bar so users can jump straight
    /// to a frequently-used library without first opening the browse
    /// window. Empty by default — users opt in via the sidebar context
    /// menu.
    @Published var favoriteLibraryIds: Set<String> = []

    /// Library the menu bar (or another out-of-band caller) wants the
    /// browse window to open with. `BrowseWindow` consumes this on appear
    /// and on `.onChange` and clears it. Nil = no pending request.
    @Published var pendingSelectedLibraryId: String?

    /// The server's processing, as the menu bar last read it (admins only; nil until read), when it
    /// was read (`endsIn` counts from then), and why the last read or pause failed.
    @Published var processing: ProcessingStatus?
    @Published var processingReadAt = Date()
    @Published var processingError: String?

    private(set) var client: APIClient?
    private(set) var authManager: AuthManager?

    /// Where the access token is kept (owner-only file, `FileTokenStore`),
    /// never UserDefaults.
    private let tokenStore: any TokenStore = FileTokenStore()

    /// Pair of platform-specific caches handed to browse views via the
    /// SwiftUI environment. macOS uses the disk-backed implementations
    /// (`MacProxyDiskCache.shared` and `MacThumbnailDiskCache.shared`, each
    /// the app's own, capped, in ~/Library/Caches/io.lumiverb.app). Defined
    /// here in `AppState` so the BrowseWindow scene can install it as an
    /// `.environment(\.cacheBundle, ...)` value at the root of the view
    /// tree without needing to know which concrete types to construct.
    let cacheBundle: CacheBundle = CacheBundle(
        proxies: MacProxyDiskCache.shared,
        thumbnails: MacThumbnailDiskCache.shared
    )

    /// Singleton scroll accessor for the macOS BrowseWindow's grid views.
    /// Wraps an `NSScrollViewBox` whose `scrollView` weak reference is
    /// populated by `NSScrollViewIntrospector` from inside whichever grid
    /// is currently on-screen. ADR-015 M2 will switch the grid views to
    /// read this from `@Environment(\.scrollAccessor)`; until then, the
    /// existing per-grid `NSScrollViewBox` plumbing is what actually
    /// drives scroll commands.
    let scrollAccessor: MacScrollAccessor = MacScrollAccessor()

    /// The settings the app's own AI (vision, whisper) and its own scan
    /// (paused or not) kept, before the server's scheduler did all the
    /// processing and all the scanning.
    private static let retiredSettingKeys = [
        "visionApiUrl", "visionModelId",
        "whisperEnabled", "whisperModelSize", "whisperLanguage", "whisperBinaryPath",
        "scanPaused",
    ]

    init() {
        // Try to restore saved server URL
        if let saved = UserDefaults.standard.string(forKey: "serverURL"), !saved.isEmpty {
            serverURL = saved
        }
        // Forget what the app's own AI and scan kept: the vision service's
        // key (a secret nothing reads any more) and their settings. A no-op
        // once gone.
        try? tokenStore.delete(key: "visionApiKey")
        for key in Self.retiredSettingKeys {
            UserDefaults.standard.removeObject(forKey: key)
        }
        // Restore favorites
        favoriteLibraryIds = Set(
            UserDefaults.standard.stringArray(forKey: "favoriteLibraryIds") ?? []
        )
    }

    // MARK: - Favorites

    func isFavoriteLibrary(_ libraryId: String) -> Bool {
        favoriteLibraryIds.contains(libraryId)
    }

    /// Toggle a library's favorite state and persist immediately.
    func toggleFavoriteLibrary(_ libraryId: String) {
        if favoriteLibraryIds.contains(libraryId) {
            favoriteLibraryIds.remove(libraryId)
        } else {
            favoriteLibraryIds.insert(libraryId)
        }
        UserDefaults.standard.set(
            Array(favoriteLibraryIds), forKey: "favoriteLibraryIds"
        )
    }

    /// Libraries that are currently marked as favorites, in the same order
    /// they appear in `libraries`. Used by the menu bar.
    var favoriteLibraries: [Library] {
        libraries.filter { favoriteLibraryIds.contains($0.libraryId) }
    }

    func configure(serverURL: String) {
        guard let url = URL(string: serverURL) else { return }
        self.serverURL = serverURL
        UserDefaults.standard.set(serverURL, forKey: "serverURL")

        let newClient = APIClient(baseURL: url)
        self.client = newClient
        self.authManager = AuthManager(client: newClient, tokenStore: tokenStore) { [weak self] auth in
            await self?.sessionEnded(auth)
        }
    }

    /// The server won't renew the session (past its 7 days, or signed out
    /// elsewhere): its token is already forgotten, so back to sign-in.
    private func sessionEnded(_ auth: AuthManager) {
        guard auth === authManager else { return }
        close()
        connectionError = "Your session has ended. Please sign in again."
    }

    private func close() {
        isAuthenticated = false
        currentUser = nil
        libraries = []
        processing = nil
        processingError = nil
    }

    /// The server or the app may have been updated since. When they no longer work together, what's open closes and
    /// the menu says which one needs an update. Nobody is signed out: the session opens again after the update
    /// (`MenuBarView`).
    func checkVersions() async {
        guard isAuthenticated, let client, let server = try? await client.serverAPI(), client === self.client,
              let problem = server.problem else { return }
        close()
        say(problem)
    }

    private func say(_ error: Error, _ message: String? = nil) {
        connectionError = message ?? APIError.said(error)
        connectionLinks = (error as? APIError)?.links(server: URL(string: serverURL)) ?? []
    }

    func tryRestoreSession() async {
        guard let client, let authManager else { return }

        isConnecting = true
        connectionError = nil

        let restored = await authManager.restoreSession()
        if restored {
            do {
                try await client.checkVersions()
                await fetchUserAndLibraries()
            } catch {
                say(error)
            }
        }
        isConnecting = false
    }

    func login(email: String, password: String) async {
        guard let authManager else { return }

        isConnecting = true
        connectionError = nil

        do {
            try await authManager.login(email: email, password: password)
            await fetchUserAndLibraries()
        } catch let error as APIError {
            switch error {
            case .unauthorized:
                connectionError = "Invalid email or password"
            case .serverError(_, let message):
                connectionError = message
            case .networkError(let message):
                connectionError = "Connection failed: \(message)"
            case .appTooOld, .serverTooOld, .notUnderstood, .notLumiverb:
                say(error)
            default:
                connectionError = "Login failed"
            }
        } catch {
            connectionError = error.localizedDescription
        }
        isConnecting = false
    }

    func logout() async {
        await authManager?.logout()
        close()
    }

    // MARK: - Pausing the server's processing (admins)

    /// Read what the server's scheduler is doing, for the menu bar. Nothing for anyone the menu
    /// doesn't offer pausing to.
    func refreshProcessing() async {
        guard let client, ProcessingPause.canPause(currentUser) else {
            processing = nil
            return
        }
        do {
            let read = try await client.processingStatus()
            guard client === self.client else { return }  // signed out or another server meanwhile
            processing = read
            processingReadAt = Date()
            processingError = nil
        } catch {
            guard client === self.client else { return }
            processingError = Self.said(error)
        }
    }

    /// Pause all of it, or a kind of work (`target`): for so many minutes, or
    /// `ProcessingPause.forever`. Pausing again takes the latest choice, as in Google Drive.
    func pauseProcessing(minutes: Int, target: ProcessingPause.Target = .all) async {
        guard let client else { return }
        var refused: String?
        do {
            try await client.pauseProcessing(minutes: minutes, target: target)
        } catch {
            refused = Self.said(error)
        }
        guard client === self.client else { return }  // signed out or another server meanwhile
        await refreshProcessing()
        // Said after the read, which would otherwise clear it: a pause that failed must show.
        if let refused, client === self.client { processingError = refused }
    }

    /// Resume all of it, what was paused on its own too.
    func resumeProcessing() async {
        guard let client else { return }
        var refused: String?
        do {
            try await client.resumeProcessing()
        } catch {
            refused = Self.said(error)
        }
        guard client === self.client else { return }
        await refreshProcessing()
        if let refused, client === self.client { processingError = refused }
    }

    private static func said(_ error: Error) -> String {
        switch error as? APIError {
        case .serverError(_, let message): return message
        case .networkError: return "Can't reach the server."
        case .unauthorized: return "Sign in again to pause."
        default: return error.localizedDescription
        }
    }

    /// Refresh the library list from the server.
    func refreshLibraries() async {
        guard let client else { return }
        do {
            let libs: LibraryListResponse = try await client.get("/v1/libraries")
            guard client === self.client, libs.wrappedValue != libraries else { return }
            libraries = libs.wrappedValue
        } catch {
            // Non-fatal — keep stale list
        }
    }

    /// Create a new library, refresh the local list, and return the created
    /// library. Throws `APIError` so callers can surface server errors (409
    /// on duplicate name, 401, etc.) inline in the UI.
    ///
    /// The `rootPath` is stored on the server as a plain POSIX path and is
    /// round-tripped to any client reading `/v1/libraries`. This is the same
    /// model the CLI uses — we're not persisting a security-scoped bookmark
    /// because the macOS app is not sandboxed (`Lumiverb.entitlements` only
    /// declares `com.apple.security.network.client`).
    @discardableResult
    func createLibrary(name: String, rootPath: String) async throws -> Library {
        guard let client else {
            throw APIError.noToken
        }
        let created: Library = try await client.post(
            "/v1/libraries",
            body: CreateLibraryRequest(name: name, rootPath: rootPath)
        )
        await refreshLibraries()
        return created
    }

    /// Whether the server lets a library's folder be chosen from here. Not
    /// known (it can't be reached): it's offered, and the server says.
    func mayChooseLibraryFolders() async -> Bool {
        let settings: AccountSettings? = try? await client?.get("/v1/tenant/settings")
        return settings?.libraryFoldersHere ?? true
    }

    /// Where the computer Lumiverb is installed on opens it. Nil: not known.
    func addressOnItsComputer() async -> String? {
        let network: NetworkSettings? = try? await client?.get("/v1/system/network")
        return network?.httpPort.map { "http://localhost:\($0)" }
    }

    // MARK: - Library settings (rename / re-root / path filters)

    /// Update a library's name and/or root path via `PATCH /v1/libraries/{id}`.
    /// Only non-nil fields are sent. Refreshes the local list on success so
    /// the sidebar immediately picks up the new values.
    ///
    /// Note: changing `rootPath` on the server does not move any files or
    /// re-scan. The server's scheduler scans the new path on its next scan.
    /// The UI should be clear that this is re-pointing, not moving.
    @discardableResult
    func updateLibrary(
        libraryId: String,
        name: String? = nil,
        rootPath: String? = nil
    ) async throws -> Library {
        guard let client else { throw APIError.noToken }
        let updated: Library = try await client.patch(
            "/v1/libraries/\(libraryId)",
            body: LibraryUpdateRequest(name: name, rootPath: rootPath)
        )
        await refreshLibraries()
        return updated
    }

    /// Fetch the current include + exclude path filters for a library.
    func listLibraryFilters(libraryId: String) async throws -> LibraryFiltersResponse {
        guard let client else { throw APIError.noToken }
        return try await client.get("/v1/libraries/\(libraryId)/filters")
    }

    /// Add a path filter. For exclude filters, pass `trashMatching: true`
    /// after previewing the count — the server will soft-trash any already
    /// indexed assets that match and return the count in `trashedCount`.
    @discardableResult
    func addLibraryFilter(
        libraryId: String,
        type: String,
        pattern: String,
        trashMatching: Bool = false
    ) async throws -> LibraryFilterItemWithType {
        guard let client else { throw APIError.noToken }
        return try await client.post(
            "/v1/libraries/\(libraryId)/filters",
            body: CreateLibraryFilterRequest(
                type: type,
                pattern: pattern,
                trashMatching: trashMatching
            )
        )
    }

    /// Count the number of already-indexed assets that would be trashed if
    /// this exclude pattern were applied. Server validates the pattern and
    /// returns 400 on invalid glob syntax — surface that to the user.
    func previewLibraryFilter(
        libraryId: String,
        type: String,
        pattern: String
    ) async throws -> PreviewFilterResponse {
        guard let client else { throw APIError.noToken }
        return try await client.post(
            "/v1/libraries/\(libraryId)/filters/preview",
            body: PreviewFilterRequest(type: type, pattern: pattern)
        )
    }

    /// Remove a library-scoped path filter. Does NOT un-trash any assets that
    /// were trashed by a prior `trashMatching` add — that's a deliberate
    /// server-side choice; deleted excludes just stop applying to future scans.
    func deleteLibraryFilter(libraryId: String, filterId: String) async throws {
        guard let client else { throw APIError.noToken }
        try await client.delete("/v1/libraries/\(libraryId)/filters/\(filterId)")
    }

    private func fetchUserAndLibraries() async {
        guard let client else { return }

        do {
            let user: CurrentUser = try await client.get("/v1/me")
            let libs: LibraryListResponse = try await client.get("/v1/libraries")
            currentUser = user
            libraries = libs.wrappedValue
            isAuthenticated = true
            connectionError = nil
        } catch {
            let firstError = error
            // Token may be expired — try refresh
            if let authManager, await authManager.refresh() {
                do {
                    let user: CurrentUser = try await client.get("/v1/me")
                    let libs: LibraryListResponse = try await client.get("/v1/libraries")
                    currentUser = user
                    libraries = libs.wrappedValue
                    isAuthenticated = true
                    connectionError = nil
                } catch {
                    say(error)
                }
            } else if connectionError == nil {
                say(firstError)
            }
            // Already set: the session ended, and said so (sessionEnded).
        }
    }
}

// MARK: - BrowseAppContext conformance

/// macOS adapter for the cross-platform `BrowseAppContext` protocol that
/// `BrowseState` consumes. `client` and `libraries` are already on
/// `AppState`.
extension AppState: BrowseAppContext {
    // The server's CLIP model (`src/producers/clip`), as iOS names it, so
    // `/v1/similar` looks up the vectors the scheduler indexed.
    var embeddingModelId: String { "clip" }
    var embeddingModelVersion: String { "ViT-B-32-openai" }
    var accountRole: String? { currentUser?.role }
}
