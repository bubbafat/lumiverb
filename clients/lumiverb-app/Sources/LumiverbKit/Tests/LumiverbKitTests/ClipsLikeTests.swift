import XCTest
import Foundation
@testable import LumiverbKit

/// Searching by a picture sent (`APIClient.clipsLike`): in every library the person can see, which the server settles,
/// or in one, named, when the server is older than that.
final class ClipsLikeTests: XCTestCase {
    private final class Asked: @unchecked Sendable {
        private let lock = NSLock()
        private var _bodies: [[String: Any]] = []
        var bodies: [[String: Any]] { lock.withLock { _bodies } }
        func note(_ request: URLRequest) {
            var data = request.httpBody ?? Data()
            if let stream = request.httpBodyStream {
                stream.open()
                var buffer = [UInt8](repeating: 0, count: 4096)
                while case let n = stream.read(&buffer, maxLength: buffer.count), n > 0 { data.append(buffer, count: n) }
                stream.close()
            }
            let body = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
            lock.withLock { _bodies.append(body) }
        }
    }

    private let asked = Asked()
    private let trips = try! JSONDecoder.snakeCase.decode(
        Library.self, from: Data(#"{"library_id": "lib_1", "name": "Trips", "root_path": "/trips"}"#.utf8))

    override func setUp() {
        super.setUp()
        MockURLProtocol.answersForServer = false
    }

    override func tearDown() {
        MockURLProtocol.requestHandler = nil
        MockURLProtocol.answersForServer = true
        super.tearDown()
    }

    /// A server whose number is `api`; nil is one from before servers had one.
    private func client(api: Int?) -> APIClient {
        let asked = asked
        MockURLProtocol.requestHandler = { request in
            let (status, body): (Int, String)
            if request.url!.path == "/v1/server" {
                (status, body) = api.map { (200, #"{"api": \#($0), "oldest_api": 1}"#) }
                    ?? (401, #"{"error": {"code": "unauthorized", "message": "Sign in.", "details": {}}}"#)
            } else {
                asked.note(request)
                (status, body) = (200, #"{"hits": [{"asset_id": "ast_1", "rel_path": "a.jpg", "distance": 0.1}], "total": 1}"#)
            }
            return (HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!,
                    Data(body.utf8))
        }
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [MockURLProtocol.self]
        return APIClient(baseURL: URL(string: "https://photos.example.com")!, session: URLSession(configuration: config),
                         accessToken: "t")
    }

    func testEveryLibraryIsAskedForByNamingNone() async throws {
        for api in [2, 3] {
            let found = try await client(api: api).clipsLike(imageB64: "xx", limit: 30, orOnlyIn: trips)
            XCTAssertEqual(found.hits.map(\.assetId), ["ast_1"])
            XCTAssertNil(found.onlyIn)
        }
        XCTAssertEqual(asked.bodies.count, 2)
        for body in asked.bodies {
            XCTAssertNil(body["library_id"])
            XCTAssertEqual(body["image_b64"] as? String, "xx")
        }
    }

    func testAnOlderServerLooksInOneAndTheAnswerSaysWhich() async throws {
        for api in [nil, 1] {
            let found = try await client(api: api).clipsLike(imageB64: "xx", limit: 30, orOnlyIn: trips)
            XCTAssertEqual(found.onlyIn?.name, "Trips")
        }
        XCTAssertEqual(asked.bodies.map { $0["library_id"] as? String }, ["lib_1", "lib_1"])
    }

    func testAnOlderServerWithNoLibraryIsntAsked() async throws {
        let found = try await client(api: 1).clipsLike(imageB64: "xx", limit: 30, orOnlyIn: nil)
        XCTAssertTrue(found.hits.isEmpty)
        XCTAssertTrue(asked.bodies.isEmpty)
    }
}

private extension JSONDecoder {
    static var snakeCase: JSONDecoder {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }
}
