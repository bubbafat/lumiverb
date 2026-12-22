import XCTest
import Foundation
@testable import LumiverbKit

/// Each server's token stays with that server, the demo's sign-in, a sign-out
/// that tells the server, and a session the server won't renew.
final class AuthManagerServerTests: XCTestCase {

    private var tokenStore: InMemoryTokenStore!

    override func setUp() {
        super.setUp()
        tokenStore = InMemoryTokenStore()
    }

    override func tearDown() {
        MockURLProtocol.requestHandler = nil
        super.tearDown()
    }

    private func makeAuth(_ server: String) -> (APIClient, AuthManager) {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [MockURLProtocol.self]
        let client = APIClient(baseURL: URL(string: server)!, session: URLSession(configuration: config))
        return (client, AuthManager(client: client, tokenStore: tokenStore))
    }

    private func reply(_ status: Int, _ json: String, to request: URLRequest) -> (HTTPURLResponse, Data) {
        let response = HTTPURLResponse(
            url: request.url!, statusCode: status,
            httpVersion: nil, headerFields: ["Content-Type": "application/json"]
        )!
        return (response, Data(json.utf8))
    }

    private let token = #"{"access_token": "jwt_new", "token_type": "bearer", "expires_in": 3600}"#

    // MARK: - One token per server

    func testTokenKeyNamesTheServer() {
        XCTAssertEqual(
            AuthManager.tokenKey(for: URL(string: "https://photos.example.com")!),
            "accessToken@https://photos.example.com"
        )
        XCTAssertNotEqual(
            AuthManager.tokenKey(for: URL(string: "https://a.example.com")!),
            AuthManager.tokenKey(for: URL(string: "https://b.example.com")!)
        )
    }

    func testTokenFromOneServerIsNeverRestoredForAnother() async throws {
        MockURLProtocol.requestHandler = { [token] request in
            self.reply(200, token, to: request)
        }
        let (_, authA) = makeAuth("https://a.example.com")
        try await authA.login(email: "user@test.com", password: "secret")

        let (clientB, authB) = makeAuth("https://b.example.com")
        let restored = await authB.restoreSession()
        XCTAssertFalse(restored)
        let tokenB = await clientB.currentToken()
        XCTAssertNil(tokenB)
        XCTAssertEqual(tokenStore.peek(key: authA.tokenKey), "jwt_new")
    }

    /// The token every server shared before is dropped, never sent: it may
    /// have come from another server than the one now chosen.
    func testSharedTokenFromBeforeIsDroppedNotSent() async throws {
        try tokenStore.save(key: "accessToken", value: "old_jwt")
        MockURLProtocol.requestHandler = { request in
            XCTFail("Nothing should be sent, got \(request.url?.path ?? "")")
            return self.reply(500, "{}", to: request)
        }
        let (client, auth) = makeAuth("https://a.example.com")

        let restored = await auth.restoreSession()

        XCTAssertFalse(restored)
        XCTAssertNil(tokenStore.peek(key: "accessToken"))
        let current = await client.currentToken()
        XCTAssertNil(current)
    }

    // MARK: - Trying the demo

    func testDemoSignInNeedsNoPassword() async throws {
        let seen = RequestRecorder()
        MockURLProtocol.requestHandler = { [token] request in
            seen.record(path: "\(request.httpMethod ?? "") \(request.url?.path ?? "")",
                        auth: request.value(forHTTPHeaderField: "Authorization"))
            XCTAssertNil(request.httpBody, "the demo's sign-in sends nothing")
            return self.reply(200, token, to: request)
        }
        let (client, auth) = makeAuth("https://try.lumiverb.io")

        try await auth.loginAsDemo()

        XCTAssertEqual(seen.requests.map(\.path), ["POST /v1/auth/demo"])
        XCTAssertNil(seen.requests.first?.auth)
        XCTAssertEqual(tokenStore.peek(key: auth.tokenKey), "jwt_new")
        let current = await client.currentToken()
        XCTAssertEqual(current, "jwt_new")
    }

    /// A server without a demo, or whose demo is off, answers 404.
    func testDemoSignInWhereThereIsNoDemo() async {
        MockURLProtocol.requestHandler = { request in
            self.reply(404, #"{"error": {"code": "not_found", "message": "Not Found"}}"#, to: request)
        }
        let (_, auth) = makeAuth("https://try.lumiverb.io")

        do {
            try await auth.loginAsDemo()
            XCTFail("Expected a 404")
        } catch APIError.serverError(let status, _) {
            XCTAssertEqual(status, 404)
        } catch {
            XCTFail("Expected serverError(404), got \(error)")
        }
        XCTAssertNil(tokenStore.peek(key: auth.tokenKey))
    }

    // MARK: - Sign-out

    /// The token is forgotten before the server is asked, so a server that
    /// doesn't answer keeps nobody waiting; then the server is told.
    func testLogoutForgetsAtOnceThenTellsTheServer() async throws {
        let (client, auth) = makeAuth("https://a.example.com")
        try tokenStore.save(key: auth.tokenKey, value: "live_jwt")
        _ = await auth.restoreSession()

        let held = DispatchSemaphore(value: 0)
        let seen = RequestRecorder()
        MockURLProtocol.requestHandler = { request in
            seen.record(path: "\(request.httpMethod ?? "") \(request.url?.path ?? "")",
                        auth: request.value(forHTTPHeaderField: "Authorization"))
            XCTAssertEqual(request.timeoutInterval, 5, "a sign-out gives up after 5 seconds")
            _ = held.wait(timeout: .now() + 10)  // the server hasn't answered yet
            let response = HTTPURLResponse(url: request.url!, statusCode: 204, httpVersion: nil, headerFields: nil)!
            return (response, Data())
        }

        let signOut = await auth.logout()

        // Forgotten while the server still hasn't answered.
        XCTAssertNil(tokenStore.peek(key: auth.tokenKey))
        let current = await client.currentToken()
        XCTAssertNil(current)
        let stillThere = await auth.hasStoredCredentials()
        XCTAssertFalse(stillThere)

        held.signal()
        await signOut?.value
        XCTAssertEqual(seen.requests.map(\.path), ["POST /v1/auth/logout"])
        XCTAssertEqual(seen.requests.first?.auth, "Bearer live_jwt")
    }

    /// Log Out while a refresh is out (the hourly token ran out a moment
    /// before): the token the refresh brings back is never kept, and the
    /// server is told to end it too, or the next launch would sign back in.
    func testLogoutDuringRefreshNeverKeepsTheNewToken() async throws {
        let (client, auth) = makeAuth("https://a.example.com")
        try tokenStore.save(key: auth.tokenKey, value: "old_jwt")
        _ = await auth.restoreSession()

        let refreshArrived = DispatchSemaphore(value: 0)
        let refreshHeld = DispatchSemaphore(value: 0)
        let seen = RequestRecorder()
        MockURLProtocol.requestHandler = { request in
            let path = request.url?.path ?? ""
            seen.record(path: "\(request.httpMethod ?? "") \(path)",
                        auth: request.value(forHTTPHeaderField: "Authorization"))
            if path == "/v1/auth/refresh" {
                refreshArrived.signal()
                _ = refreshHeld.wait(timeout: .now() + 10)  // the server hasn't answered yet
                return self.reply(200, #"{"access_token": "new_jwt", "token_type": "bearer", "expires_in": 3600}"#,
                                  to: request)
            }
            return (HTTPURLResponse(url: request.url!, statusCode: 204, httpVersion: nil, headerFields: nil)!, Data())
        }

        let refreshing = Task { await auth.refresh() }
        await withCheckedContinuation { (done: CheckedContinuation<Void, Never>) in
            DispatchQueue.global().async {
                _ = refreshArrived.wait(timeout: .now() + 10)
                done.resume()
            }
        }
        let signOut = await auth.logout()
        refreshHeld.signal()
        let renewed = await refreshing.value
        await signOut?.value

        XCTAssertFalse(renewed)
        XCTAssertNil(tokenStore.peek(key: auth.tokenKey))
        let current = await client.currentToken()
        XCTAssertNil(current)
        let stillThere = await auth.hasStoredCredentials()
        XCTAssertFalse(stillThere)

        // The refreshed token's sign-out isn't waited for by anyone.
        let deadline = Date().addingTimeInterval(5)
        while !seen.requests.contains(where: { $0.auth == "Bearer new_jwt" }) && Date() < deadline {
            try await Task.sleep(nanoseconds: 10_000_000)
        }
        let signOuts = seen.requests.filter { $0.path == "POST /v1/auth/logout" }.compactMap(\.auth)
        XCTAssertEqual(Set(signOuts), ["Bearer old_jwt", "Bearer new_jwt"])
    }

    /// "Remove from this list" signs out with a manager made just for that,
    /// which never restored the session: the stored token is still sent.
    func testLogoutFromAFreshManagerSendsTheStoredToken() async throws {
        let (_, auth) = makeAuth("https://a.example.com")
        try tokenStore.save(key: auth.tokenKey, value: "left_jwt")
        let seen = RequestRecorder()
        MockURLProtocol.requestHandler = { request in
            seen.record(path: "\(request.httpMethod ?? "") \(request.url?.path ?? "")",
                        auth: request.value(forHTTPHeaderField: "Authorization"))
            return (HTTPURLResponse(url: request.url!, statusCode: 204, httpVersion: nil, headerFields: nil)!, Data())
        }

        let signOut = await auth.logout()
        await signOut?.value

        XCTAssertNil(tokenStore.peek(key: auth.tokenKey))
        XCTAssertEqual(seen.requests.map(\.path), ["POST /v1/auth/logout"])
        XCTAssertEqual(seen.requests.first?.auth, "Bearer left_jwt")
    }

    func testLogoutWhenServerCantBeReached() async throws {
        let (_, auth) = makeAuth("https://a.example.com")
        try tokenStore.save(key: auth.tokenKey, value: "live_jwt")
        MockURLProtocol.requestHandler = { _ in throw URLError(.cannotConnectToHost) }

        let signOut = await auth.logout()
        await signOut?.value

        XCTAssertNil(tokenStore.peek(key: auth.tokenKey))
    }

    func testLogoutWithNoSessionSendsNothing() async {
        MockURLProtocol.requestHandler = { request in
            XCTFail("Nothing should be sent, got \(request.url?.path ?? "")")
            return self.reply(500, "{}", to: request)
        }
        let (_, auth) = makeAuth("https://a.example.com")

        let signOut = await auth.logout()

        XCTAssertNil(signOut)
    }

    // MARK: - A session the server won't renew

    func testRefreshWhileOfflineKeepsSession() async throws {
        let (_, auth) = makeAuth("https://a.example.com")
        try tokenStore.save(key: auth.tokenKey, value: "expired_jwt")
        let ended = SendableCounter()
        await auth.setSessionEndedHandler { _ in ended.increment() }
        MockURLProtocol.requestHandler = { _ in throw URLError(.notConnectedToInternet) }

        let renewed = await auth.refresh()

        XCTAssertFalse(renewed)
        XCTAssertEqual(tokenStore.peek(key: auth.tokenKey), "expired_jwt")
        XCTAssertEqual(ended.value, 0)
    }

    /// A demo turned off refuses its sessions' refresh ("The demo is over"):
    /// any request then ends the session, which the app is told of once.
    func testDemoTurnedOffEndsSessionOnNextRequest() async throws {
        let (client, auth) = makeAuth("https://try.lumiverb.io")
        try tokenStore.save(key: auth.tokenKey, value: "demo_jwt")
        _ = await auth.restoreSession()
        let ended = SendableCounter()
        await auth.setSessionEndedHandler { _ in ended.increment() }
        await client.setRefreshHandler { await auth.refresh() }
        MockURLProtocol.requestHandler = { request in
            self.reply(401, #"{"error": {"code": "unauthorized", "message": "The demo is over"}}"#, to: request)
        }

        do {
            let _: LibraryListResponse = try await client.get("/v1/libraries")
            XCTFail("Expected unauthorized")
        } catch APIError.unauthorized {
        } catch {
            XCTFail("Expected unauthorized, got \(error)")
        }

        XCTAssertEqual(ended.value, 1)
        XCTAssertNil(tokenStore.peek(key: auth.tokenKey))
        let current = await client.currentToken()
        XCTAssertNil(current)
    }
}
