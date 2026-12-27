import Foundation
import os.log

private let logger = Logger(subsystem: "io.lumiverb.app", category: "APIClient")

// MARK: - Errors

/// Errors from the Lumiverb API client.
public enum APIError: Error, Equatable, LocalizedError {
    case unauthorized(String)
    case serverError(statusCode: Int, message: String)
    case decodingError(String)
    case networkError(String)
    case noToken
    /// 409 `in_projects`: moving these clips to the trash hides them in
    /// projects, so the person is asked first.
    case inProjects(ProjectUsage)
    /// 426 `app_too_old`: the server no longer works with an app this old.
    case appTooOld
    /// The server is older than this app works with (`AppAPI.oldestServer`).
    case serverTooOld
    /// 400 `not_understood`: the request said something only a newer server knows.
    case notUnderstood(String)
    /// Something else answers at this address.
    case notLumiverb
    /// 400 `password_needed`: the server asks for the person's password first, as this gives more access.
    case passwordNeeded
    /// 400 `wrong_password`: not theirs. The session is still good.
    case wrongPassword

    public var errorDescription: String? {
        switch self {
        case .unauthorized(let message):
            return "Unauthorized: \(message)"
        case .serverError(let statusCode, let message):
            return "Server error (\(statusCode)): \(message)"
        case .decodingError(let message):
            return "Decoding error: \(message)"
        case .networkError(let message):
            return "Network error: \(message)"
        case .noToken:
            return "No access token"
        case .inProjects(let usage):
            return usage.question
        case .appTooOld:
            return "Update Lumiverb to use this server."
        case .serverTooOld:
            return "This server needs an update."
        case .notUnderstood:
            return "This server needs an update to do that."
        case .notLumiverb:
            return "Can't reach a Lumiverb server at this address."
        case .passwordNeeded:
            return "Type your password to do this."
        case .wrongPassword:
            return "That isn't your current password."
        }
    }

    /// An error in the words a person is shown: the server's own, else what
    /// went wrong, without codes.
    public static func said(_ error: Error) -> String {
        switch error as? APIError {
        case .serverError(_, let message): return message
        case .networkError: return "Can't reach the server."
        case .unauthorized, .noToken: return "Sign in again."
        case .decodingError: return "The server didn't answer as expected."
        default: return error.localizedDescription
        }
    }

    /// Stopped by the app itself, as when its page closed: nothing to tell anyone.
    public static func isCancellation(_ error: Error) -> Bool {
        if error is CancellationError || (error as? URLError)?.code == .cancelled { return true }
        if case .networkError(let message)? = error as? APIError { return message.lowercased().contains("cancel") }
        return false
    }
}

/// Matches the server error envelope, which every error has:
/// `{"error": {"code": "...", "message": "...", "details": {...}}}`.
struct ErrorEnvelope: Decodable {
    struct Detail: Decodable {
        let code: String
        let message: String
    }
    let error: Detail
}

/// The envelope of a 409 `in_projects`, whose details name the projects.
private struct InProjectsEnvelope: Decodable {
    struct Detail: Decodable {
        let details: ProjectUsage
    }
    let error: Detail
}

// MARK: - Client

/// Thread-safe API client for the Lumiverb REST API.
///
/// Uses `actor` for safe concurrent access to the mutable token.
/// All requests go through the shared `URLSession` with `async/await`.
public actor APIClient {
    public let baseURL: URL
    private let session: URLSession
    private var accessToken: String?
    private let decoder: JSONDecoder
    /// Callback for automatic token refresh on 401. Set by AuthManager.
    private var refreshHandler: (@Sendable () async -> Bool)?

    public init(baseURL: URL, session: URLSession = .shared, accessToken: String? = nil) {
        self.baseURL = baseURL
        self.session = session
        self.accessToken = accessToken

        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        self.decoder = decoder
    }

    public func setAccessToken(_ token: String?) {
        self.accessToken = token
    }

    /// Set a handler that will be called to refresh the token on 401.
    /// The handler should return true if refresh succeeded.
    public func setRefreshHandler(_ handler: @escaping @Sendable () async -> Bool) {
        self.refreshHandler = handler
    }

    public func currentToken() -> String? {
        accessToken
    }

    /// Extract error detail from a 401 response body for diagnostics.
    private func unauthorizedMessage(from data: Data) -> String {
        if let envelope = try? decoder.decode(ErrorEnvelope.self, from: data) {
            return envelope.error.message
        }
        return String(data: data.prefix(200), encoding: .utf8) ?? "Unauthorized"
    }

    /// Every request starts here: who's asking, and the API this app was written for, so a server that no longer
    /// works with it says so.
    private func outgoing(_ method: String, _ url: URL, token: String?) -> URLRequest {
        var request = URLRequest(url: url)
        request.httpMethod = method
        request.setValue("\(AppAPI.number)", forHTTPHeaderField: AppAPI.header)
        if method != "GET" { request.setValue("application/json", forHTTPHeaderField: "Content-Type") }
        if let token { request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") }
        return request
    }

    /// What a refusal (400 and up) says.
    private func refusal(_ status: Int, _ data: Data) -> APIError {
        guard let said = (try? decoder.decode(ErrorEnvelope.self, from: data))?.error else {
            // Not Lumiverb's words: a web page, say, from what's in front of it.
            return .serverError(statusCode: status, message: status >= 500
                ? "Lumiverb isn't running there right now." : "The server didn't answer as expected.")
        }
        switch said.code {
        case "app_too_old": return .appTooOld
        case "not_understood": return .notUnderstood(said.message)
        case "password_needed": return .passwordNeeded
        case "wrong_password": return .wrongPassword
        case "in_projects":
            if let asked = try? decoder.decode(InProjectsEnvelope.self, from: data) {
                return .inProjects(asked.error.details)
            }
        default: break
        }
        return .serverError(statusCode: status, message: said.message)
    }

    /// What the server at this address can do (`GET /v1/server`). A Lumiverb from before servers had a number
    /// refuses the question in Lumiverb's own words; anything else there isn't one.
    public func serverAPI() async throws -> ServerAPI {
        try await serverAPI(timeout: nil).server
    }

    /// Whether Lumiverb answers at this address itself, within so many seconds, and doesn't send on to another.
    public func answers(within seconds: TimeInterval) async -> Bool {
        guard let at = try? await serverAPI(timeout: seconds).at else { return false }
        return at.scheme == baseURL.scheme && at.host?.lowercased() == baseURL.host?.lowercased() && at.port == baseURL.port
    }

    private func serverAPI(timeout: TimeInterval?) async throws -> (server: ServerAPI, at: URL?) {
        var asking = outgoing("GET", baseURL.appendingPathComponent("/v1/server"), token: nil)
        if let timeout { asking.timeoutInterval = timeout }
        asking.cachePolicy = .reloadIgnoringLocalCacheData // an answer from before an update would keep them apart
        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: asking)
        } catch {
            throw APIError.networkError(error.localizedDescription)
        }
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        if status == 200, let server = try? decoder.decode(ServerAPI.self, from: data) { return (server, response.url) }
        guard (try? decoder.decode(ErrorEnvelope.self, from: data)) != nil else {
            // The web server's answer in Lumiverb's place, as for the seconds an update takes.
            if status >= 500 { throw APIError.networkError("Lumiverb isn't running there right now.") }
            throw APIError.notLumiverb
        }
        if status == 401 || status == 404 { return (.beforeNumbers, response.url) }
        throw refusal(status, data)
    }

    // MARK: - HTTP methods

    public func get<T: Decodable>(
        _ path: String,
        query: [String: String]? = nil
    ) async throws -> T {
        try await request("GET", path: path, query: query)
    }

    /// GET with explicit URLQueryItem array (supports repeated keys like f=...).
    public func get<T: Decodable>(
        _ path: String,
        queryItems: [URLQueryItem]
    ) async throws -> T {
        try await requestWithQueryItems("GET", path: path, queryItems: queryItems)
    }

    public func post<T: Decodable>(
        _ path: String,
        body: (any Encodable)? = nil
    ) async throws -> T {
        try await request("POST", path: path, body: body)
    }

    public func put<T: Decodable>(
        _ path: String,
        body: (any Encodable)? = nil
    ) async throws -> T {
        try await request("PUT", path: path, body: body)
    }

    public func patch<T: Decodable>(
        _ path: String,
        body: (any Encodable)? = nil
    ) async throws -> T {
        try await request("PATCH", path: path, body: body)
    }

    public func delete(_ path: String) async throws {
        let _: EmptyResponse = try await request("DELETE", path: path)
    }

    /// POST that skips auto-refresh on 401 (used for token refresh itself).
    public func postNoRetry<T: Decodable>(
        _ path: String,
        body: (any Encodable)? = nil
    ) async throws -> T {
        try await request("POST", path: path, body: body, skipRefresh: true)
    }

    /// POST with an explicit token, without changing the client's current token.
    /// Used by AuthManager to send the expired token to the refresh endpoint
    /// without clobbering a valid token that other requests are using.
    public func postWithToken<T: Decodable>(
        _ path: String,
        token: String,
        body: (any Encodable)? = nil
    ) async throws -> T {
        var urlRequest = outgoing("POST", baseURL.appendingPathComponent(path), token: token)

        if let body {
            let encoder = JSONEncoder()
            encoder.keyEncodingStrategy = .convertToSnakeCase
            urlRequest.httpBody = try encoder.encode(body)
        }

        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: urlRequest)
        } catch {
            throw APIError.networkError(error.localizedDescription)
        }

        guard let http = response as? HTTPURLResponse else {
            throw APIError.networkError("Invalid response")
        }

        if http.statusCode == 401 {
            throw APIError.unauthorized(unauthorizedMessage(from: data))
        }

        if http.statusCode >= 400 {
            throw refusal(http.statusCode, data)
        }

        do {
            return try decoder.decode(T.self, from: data)
        } catch {
            throw APIError.decodingError(error.localizedDescription)
        }
    }

    /// `POST /v1/auth/logout` with an explicit token, so the server refuses
    /// it from then on. Gives up after `timeout` seconds: a sign-out mustn't
    /// wait long on a server that doesn't answer. Throws unless it's a 2xx.
    public func signOut(token: String, timeout: TimeInterval) async throws {
        var urlRequest = outgoing("POST", baseURL.appendingPathComponent("/v1/auth/logout"), token: token)
        urlRequest.timeoutInterval = timeout

        let response: URLResponse
        do {
            (_, response) = try await session.data(for: urlRequest)
        } catch {
            throw APIError.networkError(error.localizedDescription)
        }
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        guard (200..<300).contains(status) else {
            throw APIError.serverError(statusCode: status, message: "Sign-out refused")
        }
    }

    /// POST without requiring an access token (used for login).
    public func postUnauthenticated<T: Decodable>(
        _ path: String,
        body: (any Encodable)? = nil
    ) async throws -> T {
        try await request("POST", path: path, body: body, authenticated: false)
    }

    /// DELETE with a JSON body (e.g. the asset ids to remove from a project).
    public func deleteWithBody<T: Decodable>(
        _ path: String,
        body: (any Encodable)? = nil
    ) async throws -> T {
        try await request("DELETE", path: path, body: body)
    }

    // MARK: - Binary data (images)

    /// Fetch raw bytes (thumbnails, proxies) with authentication.
    /// Returns `nil` for 404 (no proxy/thumbnail generated yet).
    public func getData(_ path: String) async throws -> Data? {
        guard let token = accessToken else {
            throw APIError.noToken
        }

        let urlRequest = outgoing("GET", baseURL.appendingPathComponent(path), token: token)

        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: urlRequest)
        } catch {
            throw APIError.networkError(error.localizedDescription)
        }

        guard let http = response as? HTTPURLResponse else {
            throw APIError.networkError("Invalid response")
        }

        if http.statusCode == 401 {
            // Check if token was already refreshed by another request
            let tokenUsed = urlRequest.value(forHTTPHeaderField: "Authorization")
            let currentAuth = accessToken.map { "Bearer \($0)" }
            if tokenUsed != currentAuth {
                return try await getData(path)
            }
            if let refreshHandler, await refreshHandler() {
                return try await getData(path)
            }
            throw APIError.unauthorized(unauthorizedMessage(from: data))
        }
        if http.statusCode == 404 { return nil }
        if http.statusCode >= 400 {
            throw refusal(http.statusCode, data)
        }

        return data
    }

    // MARK: - Core request

    /// `URLComponents.queryItems` leaves "+" as is, and the server reads it
    /// as a space ("iso:400+" would arrive as "iso:400 "), so it is encoded.
    static func requestURL(baseURL: URL, path: String, queryItems: [URLQueryItem]) -> URL {
        var components = URLComponents(
            url: baseURL.appendingPathComponent(path),
            resolvingAgainstBaseURL: false
        )!
        if !queryItems.isEmpty {
            components.queryItems = queryItems
            components.percentEncodedQuery = components.percentEncodedQuery?
                .replacingOccurrences(of: "+", with: "%2B")
        }
        return components.url!
    }

    private func request<T: Decodable>(
        _ method: String,
        path: String,
        query: [String: String]? = nil,
        body: (any Encodable)? = nil,
        authenticated: Bool = true,
        skipRefresh: Bool = false
    ) async throws -> T {
        if authenticated && accessToken == nil {
            throw APIError.noToken
        }

        let items = (query ?? [:]).map { URLQueryItem(name: $0.key, value: $0.value) }
        var urlRequest = outgoing(method, Self.requestURL(baseURL: baseURL, path: path, queryItems: items),
                                  token: authenticated ? accessToken : nil)

        if let body {
            let encoder = JSONEncoder()
            encoder.keyEncodingStrategy = .convertToSnakeCase
            urlRequest.httpBody = try encoder.encode(body)
        }

        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: urlRequest)
        } catch {
            logger.error("\(method, privacy: .public) \(path, privacy: .public) — network error: \(error.localizedDescription, privacy: .public)")
            throw APIError.networkError(error.localizedDescription)
        }

        guard let http = response as? HTTPURLResponse else {
            throw APIError.networkError("Invalid response")
        }

        logger.debug("\(method, privacy: .public) \(path, privacy: .public) → \(http.statusCode, privacy: .public)")

        if http.statusCode == 401 && authenticated && !skipRefresh {
            let tokenUsed = urlRequest.value(forHTTPHeaderField: "Authorization")
            let currentAuth = accessToken.map { "Bearer \($0)" }
            let bodyPreview = String(data: data.prefix(200), encoding: .utf8) ?? "(empty)"
            logger.warning("\(method, privacy: .public) \(path, privacy: .public) — 401: \(bodyPreview, privacy: .public) | token changed: \(tokenUsed != currentAuth, privacy: .public)")

            if tokenUsed != currentAuth {
                // Token changed while we were in flight — retry with current token
                return try await request(
                    method, path: path, query: query, body: body,
                    authenticated: true, skipRefresh: true
                )
            }

            if let refreshHandler, await refreshHandler() {
                return try await request(
                    method, path: path, query: query, body: body,
                    authenticated: true, skipRefresh: true
                )
            }
            throw APIError.unauthorized(unauthorizedMessage(from: data))
        } else if http.statusCode == 401 {
            throw APIError.unauthorized(unauthorizedMessage(from: data))
        }

        if http.statusCode >= 400 {
            throw refusal(http.statusCode, data)
        }

        // Handle empty responses (204 No Content, or empty body)
        if data.isEmpty || http.statusCode == 204 {
            if let empty = EmptyResponse() as? T {
                return empty
            }
        }

        do {
            return try decoder.decode(T.self, from: data)
        } catch let decodingError as DecodingError {
            let context: String
            switch decodingError {
            case .keyNotFound(let key, let ctx):
                context = "Missing key '\(key.stringValue)' at \(ctx.codingPath.map(\.stringValue).joined(separator: "."))"
            case .typeMismatch(let type, let ctx):
                context = "Type mismatch for \(type) at \(ctx.codingPath.map(\.stringValue).joined(separator: "."))"
            case .valueNotFound(let type, let ctx):
                context = "Null value for \(type) at \(ctx.codingPath.map(\.stringValue).joined(separator: "."))"
            case .dataCorrupted(let ctx):
                context = "Corrupted data at \(ctx.codingPath.map(\.stringValue).joined(separator: "."))"
            @unknown default:
                context = decodingError.localizedDescription
            }
            let preview = String(data: data.prefix(500), encoding: .utf8) ?? "(binary)"
            throw APIError.decodingError("\(context) — response: \(preview)")
        } catch {
            throw APIError.decodingError(error.localizedDescription)
        }
    }

    /// Like `request` but accepts [URLQueryItem] to support repeated keys (e.g. f=...).
    private func requestWithQueryItems<T: Decodable>(
        _ method: String,
        path: String,
        queryItems: [URLQueryItem],
        authenticated: Bool = true
    ) async throws -> T {
        if authenticated && accessToken == nil {
            throw APIError.noToken
        }

        let urlRequest = outgoing(method, Self.requestURL(baseURL: baseURL, path: path, queryItems: queryItems),
                                  token: authenticated ? accessToken : nil)

        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: urlRequest)
        } catch {
            throw APIError.networkError(error.localizedDescription)
        }

        let http = response as! HTTPURLResponse

        if http.statusCode == 401 {
            if let refreshHandler, await refreshHandler() {
                return try await requestWithQueryItems(
                    method, path: path, queryItems: queryItems,
                    authenticated: true
                )
            }
            throw APIError.unauthorized(unauthorizedMessage(from: data))
        }

        if http.statusCode >= 400 {
            throw refusal(http.statusCode, data)
        }

        if data.isEmpty || http.statusCode == 204 {
            if let empty = EmptyResponse() as? T {
                return empty
            }
        }

        do {
            return try decoder.decode(T.self, from: data)
        } catch {
            throw APIError.decodingError(error.localizedDescription)
        }
    }

    /// Like `request` but accepts pre-serialized JSON `Data` instead of
    /// an `Encodable`. Needed for the three-way color semantics where
    /// "key absent" vs "key = null" matters and `Encodable` can't express both.
    private func requestRawBody<T: Decodable>(
        _ method: String,
        path: String,
        rawBody: Data,
        skipRefresh: Bool = false
    ) async throws -> T {
        if accessToken == nil {
            throw APIError.noToken
        }

        var urlRequest = outgoing(method, baseURL.appendingPathComponent(path), token: accessToken)
        urlRequest.httpBody = rawBody

        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: urlRequest)
        } catch {
            logger.error("\(method, privacy: .public) \(path, privacy: .public) — network error: \(error.localizedDescription, privacy: .public)")
            throw APIError.networkError(error.localizedDescription)
        }

        guard let http = response as? HTTPURLResponse else {
            throw APIError.networkError("Invalid response")
        }

        logger.debug("\(method, privacy: .public) \(path, privacy: .public) → \(http.statusCode, privacy: .public)")

        if http.statusCode == 401 && !skipRefresh {
            if let refreshHandler, await refreshHandler() {
                return try await requestRawBody(
                    method, path: path, rawBody: rawBody, skipRefresh: true
                )
            }
            throw APIError.unauthorized(unauthorizedMessage(from: data))
        }

        if http.statusCode >= 400 {
            throw refusal(http.statusCode, data)
        }

        if data.isEmpty || http.statusCode == 204 {
            if let empty = EmptyResponse() as? T {
                return empty
            }
        }

        do {
            return try decoder.decode(T.self, from: data)
        } catch {
            throw APIError.decodingError(error.localizedDescription)
        }
    }
}

// MARK: - Ratings

extension APIClient {
    /// Set or update rating on a single asset.
    /// `PUT /v1/assets/{assetId}/rating`
    public func updateRating(assetId: String, body: RatingUpdateBody) async throws -> Rating {
        let response: RatingResponse = try await requestRawBody(
            "PUT", path: "/v1/assets/\(assetId)/rating", rawBody: body.jsonData()
        )
        return response.rating
    }

    /// Apply the same rating update to multiple assets.
    /// `PUT /v1/assets/ratings`
    public func batchUpdateRatings(body: BatchRatingUpdateBody) async throws -> Int {
        let response: BatchRatingResponse = try await requestRawBody(
            "PUT", path: "/v1/assets/ratings", rawBody: body.jsonData()
        )
        return response.updated
    }

    /// Bulk read ratings for a list of asset IDs.
    /// `POST /v1/assets/ratings/lookup`
    public func lookupRatings(assetIds: [String]) async throws -> [String: Rating] {
        let body = ["asset_ids": assetIds]
        let response: RatingLookupResponse = try await post(
            "/v1/assets/ratings/lookup", body: body
        )
        return response.ratings.mapValues { $0.rating }
    }
}

// MARK: - Projects

extension APIClient {
    /// `GET /v1/projects` — the caller's active projects and the ones shared with them.
    public func listProjects() async throws -> [Project] {
        let response: ProjectListResponse = try await get("/v1/projects")
        return response.items
    }

    /// `GET /v1/projects/{id}`
    public func getProject(id: String) async throws -> Project {
        try await get("/v1/projects/\(id)")
    }

    /// `POST /v1/projects`
    public func createProject(body: CreateProjectRequest) async throws -> Project {
        try await post("/v1/projects", body: body)
    }

    /// `PATCH /v1/projects/{id}`
    public func updateProject(id: String, body: UpdateProjectRequest) async throws -> Project {
        try await patch("/v1/projects/\(id)", body: body)
    }

    /// `DELETE /v1/projects/{id}` — moves the project to the trash (owner only).
    public func deleteProject(id: String) async throws {
        try await delete("/v1/projects/\(id)")
    }

    /// `POST /v1/projects/{id}/assets`
    public func addAssetsToProject(id: String, assetIds: [String]) async throws -> Int {
        let response: BatchAddResponse = try await post(
            "/v1/projects/\(id)/assets", body: AssetIdsRequest(assetIds: assetIds)
        )
        return response.added
    }

    /// `DELETE /v1/projects/{id}/assets`
    public func removeAssetsFromProject(id: String, assetIds: [String]) async throws -> Int {
        let response: BatchRemoveResponse = try await deleteWithBody(
            "/v1/projects/\(id)/assets", body: AssetIdsRequest(assetIds: assetIds)
        )
        return response.removed
    }

    /// `GET /v1/projects/{id}/assets`
    public func listProjectAssets(
        id: String,
        after: String? = nil,
        limit: Int = 200
    ) async throws -> ProjectAssetsResponse {
        var query: [String: String] = ["limit": "\(limit)"]
        if let after { query["after"] = after }
        return try await get("/v1/projects/\(id)/assets", query: query)
    }

    /// `PATCH /v1/projects/{id}/reorder`
    public func reorderProject(id: String, assetIds: [String]) async throws {
        struct OkResponse: Decodable { let ok: Bool }
        let _: OkResponse = try await patch(
            "/v1/projects/\(id)/reorder", body: AssetIdsRequest(assetIds: assetIds)
        )
    }
}

// MARK: - Trash

extension APIClient {
    /// `DELETE /v1/assets`: move a clip to the trash. Throws
    /// `APIError.inProjects` when it's in projects, unless
    /// `removeFromProjects`.
    public func trashAsset(id: String, removeFromProjects: Bool = false) async throws {
        struct Body: Encodable {
            let assetIds: [String]
            let reason = "user"
            let removeFromProjects: Bool
        }
        let _: EmptyResponse = try await deleteWithBody(
            "/v1/assets", body: Body(assetIds: [id], removeFromProjects: removeFromProjects)
        )
    }

    /// `POST /v1/assets/{id}/restore`: take a clip back out of the trash.
    public func restoreAsset(id: String) async throws {
        let _: EmptyResponse = try await post("/v1/assets/\(id)/restore")
    }
}

// MARK: - Empty response

/// Placeholder for endpoints that return no body.
public struct EmptyResponse: Decodable, Sendable {
    public init() {}
}
