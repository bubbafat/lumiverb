import XCTest
import Foundation
@testable import LumiverbKit

/// An app and a server at different versions (ADR-026): what's asked before a password is sent, what each answer
/// means, and that nobody is signed out for it.
final class VersionsTests: XCTestCase {
    private let server = URL(string: "https://photos.example.com")!
    private var asked: Asked!

    /// What was asked, in order, and the number each request said.
    private final class Asked: @unchecked Sendable {
        private let lock = NSLock()
        private var _paths: [String] = []
        private var _numbers: [String?] = []
        var paths: [String] { lock.withLock { _paths } }
        var numbers: [String?] { lock.withLock { _numbers } }
        func note(_ request: URLRequest) {
            lock.withLock {
                _paths.append(request.url!.path)
                _numbers.append(request.value(forHTTPHeaderField: "Lumiverb-Api"))
            }
        }
    }

    override func setUp() {
        super.setUp()
        asked = Asked()
        MockURLProtocol.answersForServer = false
    }

    override func tearDown() {
        MockURLProtocol.requestHandler = nil
        MockURLProtocol.answersForServer = true
        super.tearDown()
    }

    func testOneThatSendsOnToAnotherAddressDoesntAnswerThere() async {
        for (from, answers) in [("https://photos.example.com/v1/server", true), ("http://photos.example.com/v1/server", false),
                                ("https://other.test/v1/server", false), ("https://photos.example.com:8443/v1/server", false)] {
            let client = client(200, #"{"product": "lumiverb", "api": 1, "oldest_api": 1}"#)
            MockURLProtocol.requestHandler = { _ in // as after a redirect: the answer has the last address
                (HTTPURLResponse(url: URL(string: from)!, statusCode: 200, httpVersion: nil, headerFields: nil)!,
                 Data(#"{"product": "lumiverb", "api": 1, "oldest_api": 1}"#.utf8))
            }
            let found = await client.answers(within: 5)
            XCTAssertEqual(found, answers, from)
        }
    }

    func testAWebPageInLumiverbsPlaceIsntReadOut() async {
        for (status, said) in [(502, "Lumiverb isn't running there right now."), (413, "The server didn't answer as expected.")] {
            let client = client(200, "{}", then: (status, "<html><h1>Bad</h1></html>"), token: "jwt")
            do {
                let _: [String: String] = try await client.get("/v1/anything")
                XCTFail("it was refused")
            } catch {
                XCTAssertEqual(APIError.said(error), said)
            }
        }
    }

    /// A server that answers `/v1/server` with this, and signs anyone in.
    private func client(_ status: Int, _ body: String, then: (Int, String)? = nil, token: String? = nil) -> APIClient {
        let asked = asked!
        MockURLProtocol.requestHandler = { request in
            asked.note(request)
            let isServer = request.url!.path == "/v1/server"
            let (status, body) = isServer ? (status, body)
                : then ?? (200, #"{"access_token": "jwt", "token_type": "bearer", "expires_in": 3600}"#)
            return (HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!,
                    Data(body.utf8))
        }
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [MockURLProtocol.self]
        return APIClient(baseURL: server, session: URLSession(configuration: config), accessToken: token)
    }

    private func refused(_ client: APIClient) async -> APIError? {
        do { try await client.checkVersions(); return nil } catch { return error as? APIError }
    }

    private static let unauthorized = #"{"error": {"code": "unauthorized", "message": "Sign in.", "details": {}}}"#

    func testAServerThatFitsIsSignedInTo() async throws {
        let client = client(200, #"{"api": 7, "oldest_api": 1, "something_new": true}"#)
        try await AuthManager(client: client, tokenStore: InMemoryTokenStore()).login(email: "a@b.test", password: "p")
        XCTAssertEqual(asked.paths, ["/v1/server", "/v1/auth/login"])
        XCTAssertEqual(asked.numbers, ["\(AppAPI.number)", "\(AppAPI.number)"])
    }

    func testAServerFromBeforeNumbersIsSignedInTo() async throws {
        // Lumiverb refuses the question in its own words: 401 to anyone not signed in, 404 on a demo.
        for status in [401, 404] {
            let found = try await client(status, Self.unauthorized).checkVersions()
            XCTAssertEqual(found, .beforeNumbers, "\(status)")
        }
    }

    func testAPasswordIsNeverSentWhereItCantBeUsed() async {
        let elsewhere = "<!doctype html><title>Router</title>"
        for (status, body, expected) in [
            (200, #"{"api": 40, "oldest_api": \#(AppAPI.number + 1)}"#, APIError.appTooOld),
            (200, elsewhere, .notLumiverb), (404, elsewhere, .notLumiverb), (401, "", .notLumiverb),
            (200, #"{"status": "ok"}"#, .notLumiverb),
            (502, "<html>Bad gateway</html>", .networkError("Lumiverb isn't running there right now.")),
            (521, "<html>Down</html>", .networkError("Lumiverb isn't running there right now.")),
        ] {
            asked = Asked()
            let auth = AuthManager(client: client(status, body), tokenStore: InMemoryTokenStore())
            for signIn in [{ try await auth.login(email: "a@b.test", password: "p") }, { try await auth.loginAsDemo() }] {
                do {
                    try await signIn()
                    XCTFail("\(expected)")
                } catch { XCTAssertEqual(error as? APIError, expected) }
            }
            XCTAssertEqual(asked.paths, ["/v1/server", "/v1/server"], "nothing else is sent")
        }
    }

    func testWhichOneNeedsTheUpdate() {
        XCTAssertNil(ServerAPI.beforeNumbers.problem)
        XCTAssertNil(ServerAPI(api: 40, oldestApi: AppAPI.number).problem)
        XCTAssertEqual(ServerAPI(api: 40, oldestApi: AppAPI.number + 1).problem, .appTooOld)
        XCTAssertEqual(ServerAPI(api: AppAPI.oldestServer - 1, oldestApi: 0).problem, .serverTooOld)
    }

    func testEachMessageIsShortWithLinks() {
        XCTAssertEqual(APIError.said(APIError.appTooOld), "Update Lumiverb to use this server.")
        XCTAssertEqual(APIError.appTooOld.links(server: server).map(\.title), ["Use the web page", "Help"])
        XCTAssertEqual(APIError.appTooOld.links(server: server).first?.url, server)
        XCTAssertEqual(APIError.said(APIError.serverTooOld), "This server needs an update.")
        XCTAssertEqual(APIError.said(APIError.notUnderstood("…")), "This server needs an update to do that.")
        XCTAssertEqual(APIError.said(APIError.notLumiverb), "Can't reach a Lumiverb server at this address.")
        for error in [APIError.serverTooOld, .notUnderstood("…"), .notLumiverb] {
            XCTAssertEqual(error.links(server: server).map(\.title), ["Help"])
        }
        XCTAssertEqual(APIError.noToken.links(server: server), [])
    }

    func testEveryRequestSaysTheAppsNumber() async {
        let client = client(200, "{}", token: "jwt")
        struct Anything: Codable {}
        let _: Anything? = try? await client.get("/v1/a", query: ["q": "1"])
        let _: Anything? = try? await client.get("/v1/b", queryItems: [URLQueryItem(name: "f", value: "x")])
        let _: Anything? = try? await client.post("/v1/c", body: Anything())
        let _: Anything? = try? await client.postWithToken("/v1/d", token: "jwt")
        _ = try? await client.getData("/v1/e")
        try? await client.signOut(token: "jwt", timeout: 5)
        _ = try? await client.updateRating(assetId: "ast_1", body: RatingUpdateBody(favorite: true))
        XCTAssertEqual(asked.numbers.count, 7)
        XCTAssertEqual(Set(asked.numbers), ["\(AppAPI.number)"])
    }

    func testAnAppTooOldIsToldAndStaysSignedIn() async throws {
        let store = InMemoryTokenStore()
        let tooOld = (426, #"{"error": {"code": "app_too_old", "message": "…", "details": {"api": 9, "oldest_api": 5}}}"#)
        let client = client(200, "{}", then: tooOld)
        let auth = AuthManager(client: client, tokenStore: store) { _ in XCTFail("the session isn't over") }
        try store.save(key: auth.tokenKey, value: "jwt")
        _ = await auth.restoreSession()
        do {
            let _: EmptyResponse = try await client.get("/v1/me")
            XCTFail("refused")
        } catch { XCTAssertEqual(error as? APIError, .appTooOld) }
        let renewed = await auth.refresh()
        XCTAssertFalse(renewed)
        XCTAssertEqual(store.peek(key: auth.tokenKey), "jwt")
    }

    func testWhatOnlyANewerServerKnowsIsSaidAsThat() async {
        let client = client(200, "{}", then: (400, #"{"error": {"code": "not_understood", "message": "This server doesn't know the filter \"mood\".", "details": {"kind": "filter", "name": "mood"}}}"#), token: "jwt")
        do {
            let _: EmptyResponse = try await client.get("/v1/query", queryItems: [URLQueryItem(name: "f", value: "mood:calm")])
            XCTFail("refused")
        } catch { XCTAssertEqual(APIError.said(error), "This server needs an update to do that.") }
    }

    // MARK: - Answers from a newer server

    private struct Page: Decodable {
        struct Item: Decodable, Equatable { let id: Int }
        @Readable private(set) var items: [Item]
        let next: String?
    }

    private func page(_ json: String) throws -> Page { try JSONDecoder().decode(Page.self, from: Data(json.utf8)) }

    func testOneOddItemLeavesTheRestOfThePage() throws {
        let read = try page(#"{"items": [{"id": 1}, {"id": "two"}, null, {"id": 3, "new": {}}], "next": "c"}"#)
        XCTAssertEqual(read.items, [.init(id: 1), .init(id: 3)])
        XCTAssertEqual(read.next, "c", "the next page is still asked for")
        XCTAssertEqual(try page(#"{"items": []}"#).items, [])
    }

    func testAPageItCantReadAtAllIsNeverNothingHere() {
        XCTAssertThrowsError(try page(#"{"items": [{"id": "one"}, {"id": "two"}]}"#))
        XCTAssertThrowsError(try page(#"{"items": {}}"#))
        XCTAssertThrowsError(try page(#"{"next": null}"#))
    }

    func testAProjectListKeepsTheOnesItCanRead() throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let libraries = try decoder.decode(LibraryListResponse.self, from: Data(#"[{"library_id": 7}, {"library_id": "lib_1", "name": "Trips", "root_path": "/t", "last_scan_at": null}]"#.utf8))
        XCTAssertEqual(libraries.wrappedValue.map(\.name), ["Trips"])
    }
}
