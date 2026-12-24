import XCTest
@testable import LumiverbKit

/// What Share sends for the open clip.
@MainActor
final class ClipLinkTests: XCTestCase {

    private final class Context: BrowseAppContext {
        let client: APIClient?
        var libraries: [Library] = []
        var embeddingModelId = "a-model"
        var embeddingModelVersion = "1"
        var readsOnly = false
        var accountRole: String? = "viewer"
        init(server: String) { client = APIClient(baseURL: URL(string: server)!) }
    }

    private func opened(_ assetId: String, on server: String = "https://photos.example.com") throws -> BrowseState {
        let state = BrowseState(appContext: Context(server: server))
        state.selectedAssetId = assetId
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        state.assetDetail = try decoder.decode(AssetDetail.self, from: Data(#"""
        {"asset_id": "\#(assetId)", "library_id": "lib_1", "rel_path": "a/b.mov", "media_type": "video", "status": "described"}
        """#.utf8))
        return state
    }

    func testItOpensTheClipInItsLibrary() throws {
        XCTAssertEqual(try opened("ast_1").openClipLink?.absoluteString,
                       "https://photos.example.com/libraries/lib_1/browse?asset=ast_1")
    }

    func testItKeepsThePortAndAClosingSlashAddsNothing() throws {
        XCTAssertEqual(try opened("ast_1", on: "http://studio.local:6464/").openClipLink?.absoluteString,
                       "http://studio.local:6464/libraries/lib_1/browse?asset=ast_1")
    }

    func testFromAPublicProjectItOpensThere() throws {
        let state = try opened("ast_1")
        state.publicProjectId = "prj_1"
        XCTAssertEqual(state.openClipLink?.absoluteString,
                       "https://photos.example.com/public/projects/prj_1?asset=ast_1")
        // The next clip opened may not be in that project.
        state.closeLightbox()
        XCTAssertNil(state.publicProjectId)
    }

    func testThereIsNoneWhileTheNextClipLoads() throws {
        let state = try opened("ast_1")
        state.selectedAssetId = "ast_2"
        XCTAssertNil(state.openClipLink)
    }
}
