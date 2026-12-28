import XCTest
@testable import LumiverbKit

/// A group that changed on the server after its card was drawn. Whatever is done with the card
/// is answered 409 from then on, so the page shows the groups there are and says why; it used to
/// keep the card and put the refusal at the top of the list, out of sight.
@MainActor
final class ChangedGroupTests: XCTestCase {

    private final class Asked: @unchecked Sendable {
        private let lock = NSLock()
        private var list: [String] = []
        /// Notes the request, and says how many times the groups have been asked for with it.
        func add(_ request: URLRequest) -> Int {
            lock.withLock {
                list.append("\(request.httpMethod ?? "GET") \(request.url!.path)")
                return list.filter { $0 == "GET /v1/faces/clusters" }.count
            }
        }
        var all: [String] { lock.withLock { list } }
    }

    override func tearDown() {
        MockURLProtocol.requestHandler = nil
        super.tearDown()
    }

    private nonisolated static func group(_ id: String, _ size: Int) -> String {
        #"{"cluster_id": "\#(id)", "size": \#(size), "editable": \#(size), "faces": []}"#
    }

    private nonisolated static let refused = #"{"error": {"code": "refused", "message": "The reason.", "details": {}}}"#

    /// A page showing `fc_old`, on a server that has `fc_new` by the time anything is done: a
    /// naming or dismissal is answered `status`, and the groups asked for again `reload`.
    private func review(_ asked: Asked, status: Int, reload: Int = 200) async -> ClusterReviewState {
        MockURLProtocol.requestHandler = { @Sendable request in
            let loads = asked.add(request)
            let path = request.url!.path
            let (code, body): (Int, String)
            if path == "/v1/faces/clusters" {
                let groups = loads == 1 ? Self.group("fc_old", 25) : Self.group("fc_new", 26)
                code = loads == 1 ? 200 : reload
                body = code == 200
                    ? #"{"clusters": [\#(groups)], "truncated": false, "max_cluster_size": 250, "computed_at": null, "pending": false}"#
                    : Self.refused
            } else if path == "/v1/people" {
                (code, body) = (200, #"{"items": [], "next_cursor": null}"#)
            } else {
                (code, body) = (status, status == 409
                    ? #"{"error": {"code": "cluster_changed", "message": "This group changed. Reload the groups.", "details": {}}}"#
                    : Self.refused)
            }
            return (HTTPURLResponse(url: request.url!, statusCode: code, httpVersion: nil,
                                    headerFields: ["Content-Type": "application/json"])!, Data(body.utf8))
        }
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [MockURLProtocol.self]
        let state = ClusterReviewState(client: APIClient(
            baseURL: URL(string: "https://lumiverb.test")!, session: URLSession(configuration: config), accessToken: "jwt"))
        await state.loadClusters()
        XCTAssertEqual(state.clusters.map(\.clusterId), ["fc_old"])
        return state
    }

    private func showsTheGroupsAsTheyAre(_ state: ClusterReviewState, file: StaticString = #filePath, line: UInt = #line) {
        XCTAssertEqual(state.clusters.map(\.clusterId), ["fc_new"], file: file, line: line)
        XCTAssertEqual(state.error, "That group has changed. Here are the groups as they are now.", file: file, line: line)
        XCTAssertFalse(state.didNotLoad, "the list is fine", file: file, line: line)
        XCTAssertTrue(state.pendingMutations.isEmpty, file: file, line: line)
        XCTAssertEqual(state.loads, 2, "the cards ask again who their group looks like", file: file, line: line)
    }

    func testNamingItAsSomeoneShowsTheGroupsAsTheyAre() async {
        let asked = Asked()
        let state = await review(asked, status: 409)

        await state.mergeCluster("fc_old", intoPersonId: "per_1")

        showsTheGroupsAsTheyAre(state)
        XCTAssertEqual(asked.all.suffix(2), ["POST /v1/faces/clusters/fc_old/name", "GET /v1/faces/clusters"])
    }

    func testNamingItAsANewPersonDoesToo() async {
        let state = await review(Asked(), status: 409)
        await state.tagCluster("fc_old", as: "Marion Quill")
        showsTheGroupsAsTheyAre(state)
    }

    func testDismissingItDoesToo() async {
        let state = await review(Asked(), status: 409)
        await state.dismissCluster("fc_old")
        showsTheGroupsAsTheyAre(state)
        XCTAssertNil(state.lastDismissedPersonId, "nothing was dismissed, so nothing to undo")
    }

    /// Only a changed group is a reason to load them again: anything else may work on a second try.
    func testAnotherRefusalKeepsTheCardAndSaysWhy() async {
        let asked = Asked()
        let state = await review(asked, status: 500)

        await state.mergeCluster("fc_old", intoPersonId: "per_1")
        XCTAssertEqual(state.error, "Couldn't save the name. The reason.")
        await state.dismissCluster("fc_old")
        XCTAssertEqual(state.error, "Couldn't dismiss the group. The reason.")

        XCTAssertEqual(state.clusters.map(\.clusterId), ["fc_old"])
        XCTAssertEqual(asked.all.filter { $0 == "GET /v1/faces/clusters" }.count, 1, "not loaded again")
    }

    func testWhenTheGroupsWontLoadEitherThatIsWhatIsSaid() async {
        let state = await review(Asked(), status: 409, reload: 500)
        await state.mergeCluster("fc_old", intoPersonId: "per_1")
        XCTAssertEqual(state.error, "Couldn't load the groups. The reason.")
        XCTAssertTrue(state.didNotLoad)
        XCTAssertEqual(state.loads, 1, "nothing new was loaded")
    }
}
