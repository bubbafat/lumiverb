import XCTest
@testable import LumiverbKit

/// A demo session may only read, and a demo server answers ratings lookups
/// 404: opening a photo there mustn't ask for its rating, or fail.
@MainActor
final class ReadsOnlyBrowseTests: XCTestCase {

    private final class Context: BrowseAppContext {
        let client: APIClient?
        let readsOnly: Bool
        var libraries: [Library] = []
        var embeddingModelId = "clip"
        var embeddingModelVersion = "ViT-B-32-openai"
        init(client: APIClient, readsOnly: Bool) {
            self.client = client
            self.readsOnly = readsOnly
        }
    }

    override func tearDown() {
        MockURLProtocol.requestHandler = nil
        super.tearDown()
    }

    private func openPhoto(readsOnly: Bool) async -> (BrowseState, [String]) {
        let seen = RequestRecorder()
        MockURLProtocol.requestHandler = { request in
            let path = request.url?.path ?? ""
            seen.record(path: path, auth: nil)
            let (status, json): (Int, String) = path == "/v1/assets/a1"
                ? (200, #"{"asset_id": "a1", "library_id": "l1", "rel_path": "p.jpg", "media_type": "image", "status": "described"}"#)
                : path == "/v1/assets/ratings/lookup"
                ? (readsOnly ? 404 : 200, readsOnly ? #"{"error": {"code": "not_found", "message": "Not Found"}}"# : #"{"ratings": {}}"#)
                : (500, "{}")
            let response = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil,
                                           headerFields: ["Content-Type": "application/json"])!
            return (response, Data(json.utf8))
        }
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [MockURLProtocol.self]
        let client = APIClient(baseURL: URL(string: "https://try.lumiverb.io")!,
                               session: URLSession(configuration: config), accessToken: "jwt")
        let state = BrowseState(appContext: Context(client: client, readsOnly: readsOnly))
        await state.loadAssetDetail(assetId: "a1")
        return (state, seen.requests.map(\.path))
    }

    func testDemoOpensPhotoWithoutAskingForRatings() async {
        let (state, paths) = await openPhoto(readsOnly: true)
        XCTAssertEqual(paths, ["/v1/assets/a1"])
        XCTAssertEqual(state.assetDetail?.assetId, "a1")
        XCTAssertNil(state.error)
    }

    func testOtherSessionsStillAskForRatings() async {
        let (_, paths) = await openPhoto(readsOnly: false)
        XCTAssertEqual(paths, ["/v1/assets/a1", "/v1/assets/ratings/lookup"])
    }
}
