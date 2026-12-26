import XCTest
@testable import LumiverbKit

/// "+23" on a card in Review Faces: the faces past the sample it starts with.
@MainActor
final class ClusterFacesTests: XCTestCase {

    private final class Asked: @unchecked Sendable {
        private let lock = NSLock()
        private var list: [URL] = []
        func add(_ url: URL) { lock.withLock { list.append(url) } }
        var queries: [String] { lock.withLock { list.map { $0.query ?? "" } } }
    }

    override func tearDown() {
        MockURLProtocol.requestHandler = nil
        super.tearDown()
    }

    private nonisolated static func face(_ n: Int) -> String { #"{"face_id": "f\#(n)", "asset_id": "a\#(n)"}"# }

    /// Answers `/v1/faces/clusters/…/faces` in pages, as the server does.
    private func review(_ asked: Asked, total: Int, status: Int = 200) -> ClusterReviewState {
        MockURLProtocol.requestHandler = { @Sendable request in
            asked.add(request.url!)
            let query = URLComponents(url: request.url!, resolvingAgainstBaseURL: false)!.queryItems ?? []
            let limit = Int(query.first { $0.name == "limit" }?.value ?? "50")!
            let start = query.first { $0.name == "after" }.map { Int($0.value!.dropFirst())! + 1 } ?? 0
            let end = min(start + limit, total)
            let items = (start..<end).map(Self.face).joined(separator: ",")
            let next = end < total ? "\"f\(end - 1)\"" : "null"
            let body = status == 200
                ? #"{"items": [\#(items)], "total": \#(total), "next_cursor": \#(next)}"#
                : #"{"error": {"code": "cluster_changed", "message": "This group has changed.", "details": {}}}"#
            return (HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil,
                                    headerFields: ["Content-Type": "application/json"])!, Data(body.utf8))
        }
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [MockURLProtocol.self]
        return ClusterReviewState(client: APIClient(
            baseURL: URL(string: "https://lumiverb.test")!, session: URLSession(configuration: config), accessToken: "jwt"))
    }

    private func cluster(size: Int, sample: [Int]) throws -> ClusterItem {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let faces = sample.map(Self.face).joined(separator: ",")
        return try decoder.decode(ClusterItem.self, from: Data(
            #"{"cluster_id": "fc_a", "size": \#(size), "editable": \#(size), "faces": [\#(faces)]}"#.utf8))
    }

    func testTheOthersFollowTheSampleEachOnce() async throws {
        let asked = Asked()
        let state = review(asked, total: 31)
        let cluster = try cluster(size: 31, sample: [30, 4, 9])  // the sample's order isn't the list's
        XCTAssertEqual(state.facesLeft(of: cluster), 28)

        await state.loadMoreFaces(of: cluster)

        let ids = state.faces(of: cluster).map(\.faceId)
        XCTAssertEqual(ids.prefix(3), ["f30", "f4", "f9"])
        XCTAssertEqual(ids.count, 31)
        XCTAssertEqual(Set(ids).count, 31)
        XCTAssertEqual(state.facesLeft(of: cluster), 0)
        await state.loadMoreFaces(of: cluster)
        XCTAssertEqual(asked.queries.count, 1, "nothing left to ask for")
    }

    func testABigGroupComesAHundredAtATime() async throws {
        let asked = Asked()
        let state = review(asked, total: 250)
        let cluster = try cluster(size: 250, sample: [0, 1])
        await state.loadMoreFaces(of: cluster)
        XCTAssertEqual(state.facesLeft(of: cluster), 150)
        await state.loadMoreFaces(of: cluster)
        await state.loadMoreFaces(of: cluster)
        XCTAssertEqual(state.faces(of: cluster).count, 250)
        XCTAssertEqual(state.facesLeft(of: cluster), 0)
        XCTAssertEqual(asked.queries.count, 3)
    }

    /// Faces gone since the clusters were computed leave no "+2" that does nothing.
    func testFewerThanItSaidLeavesNothingToAskFor() async throws {
        let state = review(Asked(), total: 29)
        let cluster = try cluster(size: 31, sample: [0])
        await state.loadMoreFaces(of: cluster)
        XCTAssertEqual(state.faces(of: cluster).count, 29)
        XCTAssertEqual(state.facesLeft(of: cluster), 0)
    }

    func testAGroupThatChangedSaysSo() async throws {
        let state = review(Asked(), total: 31, status: 409)
        let cluster = try cluster(size: 31, sample: [0])
        await state.loadMoreFaces(of: cluster)
        XCTAssertEqual(state.error, "Couldn't show the other faces: This group has changed.")
        XCTAssertEqual(state.faces(of: cluster).count, 1)
        XCTAssertTrue(state.loadingFaces.isEmpty)
    }
}
