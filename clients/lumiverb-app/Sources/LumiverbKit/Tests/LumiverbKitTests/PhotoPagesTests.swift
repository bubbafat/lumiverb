import XCTest
@testable import LumiverbKit

/// The photo viewer's pages, and turning them. A swipe drags the next
/// clip in, so the open clip changes mid-swipe: its details must follow
/// it, and never land on the clip swiped on to.
@MainActor
final class PhotoPagesTests: XCTestCase {

    // MARK: - Which pages

    func testPagesAreTheListTheOpenClipIsIn() {
        XCTAssertEqual(PhotoPages.pages(["a", "b", "c"], open: "b"), ["a", "b", "c"])
    }

    /// Two faces of one group in the same photo name it twice.
    func testAClipNamedTwiceHasOnePage() {
        XCTAssertEqual(PhotoPages.pages(["a", "b", "b", "c", "a"], open: "c"), ["a", "b", "c"])
    }

    func testAClipInNoListIsItsOwnOnlyPage() {
        XCTAssertEqual(PhotoPages.pages(["a", "b"], open: "z"), ["z"])
        XCTAssertEqual(PhotoPages.pages([], open: "z"), ["z"])
    }

    func testNothingOpenHasNoPages() {
        XCTAssertEqual(PhotoPages.pages(["a", "b"], open: nil), [])
    }

    // MARK: - What to load ahead

    func testTheNextPageIsLoadedBeforeTheOneBefore() {
        XCTAssertEqual(PhotoPages.ahead(of: "b", in: ["a", "b", "c"]), ["c", "a"])
    }

    func testTheEndsHaveOneNeighbour() {
        XCTAssertEqual(PhotoPages.ahead(of: "a", in: ["a", "b", "c"]), ["b"])
        XCTAssertEqual(PhotoPages.ahead(of: "c", in: ["a", "b", "c"]), ["b"])
    }

    func testAloneOrUnknownHasNone() {
        XCTAssertEqual(PhotoPages.ahead(of: "a", in: ["a"]), [])
        XCTAssertEqual(PhotoPages.ahead(of: "z", in: ["a", "b"]), [])
    }

    // MARK: - Which way a slide goes

    func testALaterPageSlidesForwardAndAnEarlierOneBack() {
        XCTAssertFalse(PhotoPages.isBack(from: "a", to: "c", before: [], now: ["a", "b", "c"]))
        XCTAssertTrue(PhotoPages.isBack(from: "c", to: "a", before: [], now: ["a", "b", "c"]))
    }

    /// The clip showing was trashed: it is in no list now.
    func testATrashedClipsNeighbourComesInFromWhereItWas() {
        XCTAssertFalse(PhotoPages.isBack(from: "b", to: "c", before: ["a", "b", "c"], now: ["a", "c"]))
        XCTAssertTrue(PhotoPages.isBack(from: "c", to: "b", before: ["a", "b", "c"], now: ["a", "b"]))
    }

    func testNothingShowingOrUnknownGoesForward() {
        XCTAssertFalse(PhotoPages.isBack(from: nil, to: "a", before: [], now: ["a", "b"]))
        XCTAssertFalse(PhotoPages.isBack(from: "z", to: "a", before: ["a"], now: ["a", "b"]))
    }

    // MARK: - Turning a page

    private final class Context: BrowseAppContext {
        let client: APIClient?
        let readsOnly = false
        var libraries: [Library] = []
        var embeddingModelId = "a-model"
        var embeddingModelVersion = "1"
        init(client: APIClient) { self.client = client }
    }

    override func tearDown() {
        MockURLProtocol.requestHandler = nil
        super.tearDown()
    }

    /// A viewer over `ids`, on a server that knows every clip asked for.
    private func viewer(_ ids: [String], faces: [String]? = nil) -> BrowseState {
        MockURLProtocol.requestHandler = { request in
            let path = request.url?.path ?? ""
            let json = path == "/v1/assets/ratings/lookup"
                ? #"{"ratings": {}}"#
                : #"{"asset_id": "\#(path.split(separator: "/").last ?? "")", "library_id": "l1", "rel_path": "p.jpg", "media_type": "image", "status": "described"}"#
            let response = HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil,
                                           headerFields: ["Content-Type": "application/json"])!
            return (response, Data(json.utf8))
        }
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [MockURLProtocol.self]
        let client = APIClient(baseURL: URL(string: "https://lumiverb.test")!,
                               session: URLSession(configuration: config), accessToken: "jwt")
        let state = BrowseState(appContext: Context(client: client))
        state.displayedAssetIdsOverride = ids
        state.displayedFaceIdsOverride = faces
        return state
    }


    /// Everything the viewer asked for has been answered, so nothing arrives
    /// after the test has taken its server away.
    private func settled(_ state: BrowseState) async {
        await state.turnTask?.value
        await state.aheadTask?.value
    }

    func testASwipeMovesTheOpenClipAtOnceAndItsDetailsComeWithIt() async {
        let state = viewer(["a", "b", "c"], faces: ["fa", "fb", "fc"])
        await state.showInLightbox("a")
        XCTAssertEqual(state.lightboxPages, ["a", "b", "c"])
        // "b" is a swipe away: its details were asked for ahead, as its picture is.
        await state.aheadTask?.value

        state.turnLightbox(to: "b")
        // Before anything else runs: the pages and the open clip agree,
        XCTAssertEqual(state.selectedAssetId, "b")
        XCTAssertEqual(state.pendingHighlightFaceId, "fb", "the group's face on this photo is the one outlined")
        // and what the bars say of it is here with it, not a moment after.
        XCTAssertEqual(state.assetDetail?.assetId, "b")
        XCTAssertFalse(state.isLoadingDetail)
        await settled(state)
    }

    func testAClipThatWasNotAskedAheadIsNotKnownYet() async {
        let state = viewer(["a", "b", "c"])
        await state.showInLightbox("a")
        await state.aheadTask?.value

        // Two pages on: not one a swipe leads to from "a".
        state.turnLightbox(to: "c")
        XCTAssertNil(state.assetDetail, "the last clip's details aren't this one's: nothing acts on them")
        XCTAssertTrue(state.isLoadingDetail)
        XCTAssertEqual(state.clipDetail.shown?.assetId, "a", "the bars draw from them until c's come")

        for _ in 0..<500 where state.assetDetail == nil {
            try? await Task.sleep(for: .milliseconds(10))
        }
        XCTAssertEqual(state.assetDetail?.assetId, "c")
        XCTAssertEqual(state.clipDetail.shown?.assetId, "c")
        await settled(state)
    }

    func testTurningToTheOpenClipDoesNothing() async {
        let state = viewer(["a", "b"])
        await state.showInLightbox("a")
        state.turnLightbox(to: "a")
        XCTAssertEqual(state.assetDetail?.assetId, "a", "nothing was cleared or asked for again")
        await settled(state)
    }

    /// Swiping on while a clip's details are on their way is the usual
    /// case when paging quickly: they mustn't land on the next clip.
    func testDetailsThatArriveAfterSwipingOnAreDropped() async {
        let state = viewer(["a", "b"])
        let first = Task { await state.loadAssetDetail(assetId: "a") }
        while state.selectedAssetId != "a" { await Task.yield() }
        // Its answer can't be taken in before this: we hold the main actor.
        state.selectedAssetId = "b"
        await first.value
        XCTAssertNil(state.assetDetail, "a's details arrived with b open")
        XCTAssertNil(state.error)
    }
}
