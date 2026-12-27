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
    private func review(_ asked: Asked, total: Int, status: Int = 200, clusters: String = "") -> ClusterReviewState {
        MockURLProtocol.requestHandler = { @Sendable request in
            asked.add(request.url!)
            if request.url!.path.hasSuffix("/clusters") {
                return (HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil,
                                        headerFields: ["Content-Type": "application/json"])!,
                        Data(#"{"clusters": [\#(clusters)], "truncated": false, "max_cluster_size": 250, "computed_at": null, "pending": false}"#.utf8))
            }
            let query = URLComponents(url: request.url!, resolvingAgainstBaseURL: false)!.queryItems ?? []
            let limit = Int(query.first { $0.name == "limit" }?.value ?? "50")!
            let start = query.first { $0.name == "after" }.map { Int($0.value!.dropFirst())! + 1 } ?? 0
            let end = min(start + limit, total)
            let items = (start..<end).map(Self.face).joined(separator: ",")
            let next = end < total ? "\"f\(end - 1)\"" : "null"
            let body = status == 200
                ? #"{"items": [\#(items)], "total": \#(total), "next_cursor": \#(next)}"#
                : #"{"error": {"code": "refused", "message": "The reason.", "details": {}}}"#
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

    /// A group that isn't there any more takes its "+23" with it.
    func testAGroupThatChangedShowsTheGroupsAsTheyAre() async throws {
        let state = review(Asked(), total: 31, status: 409,
                           clusters: #"{"cluster_id": "fc_b", "size": 4, "editable": 4, "faces": []}"#)
        await state.loadMoreFaces(of: try cluster(size: 31, sample: [0]))
        XCTAssertEqual(state.clusters.map(\.clusterId), ["fc_b"])
        XCTAssertEqual(state.error, "That group has changed. Here are the groups as they are now.")
        XCTAssertTrue(state.loadingFaces.isEmpty)
    }

    func testAnotherFailureSaysWhyAndKeepsTheGroup() async throws {
        let state = review(Asked(), total: 31, status: 500)
        let cluster = try cluster(size: 31, sample: [0])
        await state.loadMoreFaces(of: cluster)
        XCTAssertEqual(state.error, "Couldn't show the other faces: The reason.")
        XCTAssertEqual(state.facesLeft(of: cluster), 30)
    }

    func testAFailureIsSaidInPlainWords() async {
        let state = review(Asked(), total: 0)
        for (status, body, expected) in [
            (500, #"{"error": {"code": "internal", "message": "Something went wrong.", "details": {}}}"#,
             "Couldn't load the groups. Something went wrong."),
            (200, "<html>", "Couldn't load the groups. The server didn't answer as expected."),
        ] {
            MockURLProtocol.requestHandler = { @Sendable request in
                (HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!, Data(body.utf8))
            }
            await state.loadClusters()
            XCTAssertEqual(state.error, expected)
        }
    }

    func testAnUndoThatFailsCanBeAskedForAgain() async throws {
        let state = review(Asked(), total: 0)
        MockURLProtocol.requestHandler = { @Sendable request in
            let isUndo = request.httpMethod == "DELETE"
            let body = isUndo ? #"{"error": {"code": "internal", "message": "The reason.", "details": {}}}"#
                : #"{"cluster_id": "fc_a", "person_id": "per_x", "face_count": 1, "faces": 1}"#
            return (HTTPURLResponse(url: request.url!, statusCode: isUndo ? 500 : 200, httpVersion: nil, headerFields: nil)!,
                    Data(body.utf8))
        }
        await state.dismissCluster("fc_a")
        XCTAssertEqual(state.lastDismissedPersonId, "per_x")
        await state.undoLastDismiss()
        XCTAssertEqual(state.error, "Couldn't undo that. The reason.")
        XCTAssertEqual(state.lastDismissedPersonId, "per_x", "Undo is still there")
        XCTAssertFalse(state.didNotLoad, "the list is fine")
    }

    func testPeopleThatDidntLoadCanBeAskedForAgain() async {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [MockURLProtocol.self]
        let state = PeopleState(client: APIClient(
            baseURL: URL(string: "https://lumiverb.test")!, session: URLSession(configuration: config), accessToken: "jwt"))
        MockURLProtocol.requestHandler = { @Sendable _ in throw URLError(.cannotConnectToHost) }
        await state.loadIfNeeded()
        XCTAssertEqual(state.peopleError, "Couldn't load the people. Can't reach the server.")
        MockURLProtocol.requestHandler = { @Sendable request in
            (HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: nil)!, Data(
                #"{"items": [{"person_id": "per_a", "display_name": "Ada", "face_count": 1, "confirmation_count": 0, "can_edit": true}], "next_cursor": null}"#.utf8))
        }
        await state.tryAgain()
        XCTAssertNil(state.peopleError)
        XCTAssertEqual(state.people.map(\.displayName), ["Ada"])
    }
}
