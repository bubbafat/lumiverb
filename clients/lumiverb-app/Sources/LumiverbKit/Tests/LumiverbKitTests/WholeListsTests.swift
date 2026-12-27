import XCTest
@testable import LumiverbKit

/// A project's, a person's and the favorites' own lists: all of each is listed, so its grid can go to any day.
@MainActor
final class WholeListsTests: XCTestCase {
    private var client: APIClient!

    override func setUp() async throws {
        let session = URLSessionConfiguration.ephemeral
        session.protocolClasses = [MockURLProtocol.self]
        client = APIClient(
            baseURL: URL(string: "http://localhost:8000")!, session: URLSession(configuration: session), accessToken: "t")
    }

    override func tearDown() async throws { MockURLProtocol.requestHandler = nil }

    /// Answers a path a page at a time; `refused` are the cursors it doesn't answer, and `asked` those it was asked for.
    private final class Pages: @unchecked Sendable {
        private let lock = NSLock()
        private var all: [[String]]
        private var refusing: Set<String> = []
        private var asks: [String] = []
        let path: String
        let item: @Sendable (String) -> [String: Any]

        init(_ path: String, _ all: [[String]], item: @escaping @Sendable (String) -> [String: Any]) {
            (self.path, self.all, self.item) = (path, all, item)
        }

        var asked: [String] { lock.withLock { asks } }
        func refuse(_ cursors: Set<String>) { lock.withLock { refusing = cursors } }
        func hold(_ pages: [[String]]) { lock.withLock { all = pages } }

        func serve() {
            MockURLProtocol.requestHandler = { [self] request in
                let parts = URLComponents(url: request.url!, resolvingAgainstBaseURL: false)!
                XCTAssertEqual(parts.path, path)
                let after = parts.queryItems?.first { $0.name == "after" }?.value ?? "0"
                return try lock.withLock {
                    asks.append(after)
                    let refuses = refusing.contains(after)
                    let at = Int(after)!
                    var body: [String: Any] = ["items": all[at].map(item)]
                    if at + 1 < all.count { body["next_cursor"] = String(at + 1) }
                    return (HTTPURLResponse(url: request.url!, statusCode: refuses ? 503 : 200, httpVersion: nil,
                                            headerFields: nil)!,
                            refuses ? Data() : try JSONSerialization.data(withJSONObject: body))
                }
            }
        }
    }

    private nonisolated static func clip(_ id: String) -> [String: Any] {
        ["asset_id": id, "library_id": "l", "library_name": "L", "rel_path": "\(id).jpg", "file_size": 1,
         "media_type": "image/jpeg", "status": "ready"]
    }

    func testFavoritesPastTheFirstPageAreListed() async {
        let pages = Pages("/v1/query", [["a", "b"], ["c"], ["d"]], item: { Self.clip($0) })
        pages.serve()
        let favorites = FavoritesState()

        let came = await favorites.load(client)

        XCTAssertEqual(favorites.items.map(\.assetId), ["a", "b", "c", "d"])
        XCTAssertEqual(came, ["a", "b", "c", "d"])
        XCTAssertFalse(favorites.hasMore)
        XCTAssertNil(favorites.error)
    }

    func testFavoritesThatDidNotAllComeSaySo() async {
        let pages = Pages("/v1/query", [["a"], ["b"], ["c"]], item: { Self.clip($0) })
        pages.refuse(["2"])
        pages.serve()
        let favorites = FavoritesState()

        let came = await favorites.load(client)

        XCTAssertEqual(favorites.items.map(\.assetId), ["a", "b"])
        XCTAssertTrue(favorites.hasMore, "its last day may not be whole")
        XCTAssertFalse(favorites.listed.isWhole(nil))
        XCTAssertTrue(favorites.error!.hasPrefix("Couldn't load all of your favorites."), favorites.error!)
        XCTAssertEqual(came, ["a", "b"])
    }

    func testARefreshThatFailsKeepsTheFavoritesShown() async {
        let pages = Pages("/v1/query", [["a"], ["b"]], item: { Self.clip($0) })
        pages.serve()
        let favorites = FavoritesState()
        await favorites.load(client)

        pages.hold([["b"], ["c"]])
        pages.refuse(["1"])
        await favorites.load(client)
        XCTAssertEqual(favorites.items.map(\.assetId), ["a", "b"])
        XCTAssertTrue(favorites.error!.hasPrefix("Couldn't refresh your favorites."), favorites.error!)
        XCTAssertTrue(favorites.listed.isWhole(nil), "those shown are all of what there was")

        pages.refuse([])
        await favorites.load(client)
        XCTAssertEqual(favorites.items.map(\.assetId), ["b", "c"])
        XCTAssertNil(favorites.error)
    }

    func testTheRestOfAProjectComesInTogether() async {
        let pages = Pages("/v1/projects/p/assets", [["a"], ["b"], ["c"]], item: { Self.clip($0) })
        pages.serve()
        let state = CollectionsState(client: client)
        let project = Project(
            projectId: "p", name: "P", description: nil, coverAssetId: nil, ownerUserId: "u", visibility: "private",
            ownership: "own", sortOrder: "manual", assetCount: 3, createdAt: "", updatedAt: "")
        await state.openCollectionDetail(project)
        XCTAssertEqual(state.collectionAssets.map(\.assetId), ["a"])

        pages.refuse(["2"])
        await state.loadRest()
        XCTAssertEqual(state.collectionAssets.map(\.assetId), ["a", "b"])
        XCTAssertEqual(state.nextCursor, "2", "where to go on from")
        XCTAssertNotNil(state.assetsError)
        XCTAssertNil(state.error, "not what's wrong with the list of projects")

        pages.refuse([])
        await state.loadRest()
        XCTAssertEqual(state.collectionAssets.map(\.assetId), ["a", "b", "c"])
        XCTAssertNil(state.nextCursor)
        XCTAssertNil(state.assetsError)
        XCTAssertEqual(pages.asked, ["0", "1", "2", "2"])
    }

    func testAProjectThatDidNotLoadSaysSoAndLoadsAgain() async {
        let pages = Pages("/v1/projects/p/assets", [["a"]], item: { Self.clip($0) })
        pages.refuse(["0"])
        pages.serve()
        let state = CollectionsState(client: client)
        let project = Project(
            projectId: "p", name: "P", description: nil, coverAssetId: nil, ownerUserId: "u", visibility: "private",
            ownership: "own", sortOrder: "manual", assetCount: 1, createdAt: "", updatedAt: "")
        await state.openCollectionDetail(project)
        XCTAssertTrue(state.collectionAssets.isEmpty)
        XCTAssertNotNil(state.assetsError, "not the same as an empty one")

        pages.refuse([])
        await state.openCollectionDetail(project)
        XCTAssertEqual(state.collectionAssets.map(\.assetId), ["a"])
        XCTAssertNil(state.assetsError)
    }

    func testTheRestOfAPersonsPhotosComeInTogether() async {
        let pages = Pages("/v1/people/ada/faces", [["1", "2"], ["3"], ["4"]]) { face in
            // Two faces in one clip are one of the person's photos.
            ["face_id": face, "asset_id": face == "2" ? "clip1" : "clip\(face)", "media_type": "image/jpeg"]
        }
        pages.serve()
        let state = PeopleState(client: client)
        state.selectedPerson = PersonItem(
            personId: "ada", displayName: "Ada", faceCount: 3, representativeFaceId: nil, representativeAssetId: nil,
            confirmationCount: 0, canEdit: true)
        await state.loadNextFacesPage()
        XCTAssertEqual(state.personClips.map(\.assetId), ["clip1"])

        await state.loadRestOfFaces()
        XCTAssertEqual(state.personClips.map(\.assetId), ["clip1", "clip3", "clip4"])
        XCTAssertFalse(state.hasMoreFaces)
        XCTAssertNil(state.nextFacesCursor)
        XCTAssertFalse(state.isLoadingFaces)
    }
}
