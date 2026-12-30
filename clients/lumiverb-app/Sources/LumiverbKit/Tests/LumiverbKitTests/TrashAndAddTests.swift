import XCTest
@testable import LumiverbKit

/// Moving the open clip to the trash and back, adding clips to projects,
/// and who is offered either.
@MainActor
final class TrashAndAddTests: XCTestCase {

    private final class Context: BrowseAppContext {
        let client: APIClient?
        var libraries: [Library] = []
        var embeddingModelId = "a-model"
        var embeddingModelVersion = "1"
        var readsOnly = false
        var accountRole: String? = "admin"
        init(client: APIClient) { self.client = client }
    }

    /// Answers by "METHOD /path"; keeps what was asked, with its body.
    private final class Server: @unchecked Sendable {
        private let lock = NSLock()
        private var asked: [(call: String, body: [String: Any], bearer: String?)] = []
        var answers: [String: (Int, String)] = [:]
        /// What a ratings lookup answers once a star or heart has been saved.
        var lookupOnceRated: (Int, String)?

        var calls: [String] { lock.withLock { asked.map(\.call) } }
        func bodies(_ call: String) -> [[String: Any]] {
            lock.withLock { asked.filter { $0.call == call }.map(\.body) }
        }

        func bearers(_ call: String) -> [String?] {
            lock.withLock { asked.filter { $0.call == call }.map(\.bearer) }
        }

        func answer(_ request: URLRequest) -> (HTTPURLResponse, Data) {
            let path = request.url!.path
            let call = "\(request.httpMethod!) \(path)"
            var data = Data()
            if let stream = request.httpBodyStream {
                stream.open()
                var buffer = [UInt8](repeating: 0, count: 4096)
                while case let n = stream.read(&buffer, maxLength: buffer.count), n > 0 { data.append(buffer, count: n) }
            }
            let body = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
            let (status, json): (Int, String) = lock.withLock {
                asked.append((call, body, request.value(forHTTPHeaderField: "Authorization")))
                if request.httpMethod == "PUT", path.hasSuffix("/rating"), let then = lookupOnceRated {
                    answers["POST /v1/assets/ratings/lookup"] = then
                }
                if let given = answers[call] { return given }
                if call == "POST /v1/assets/ratings/lookup" { return (200, #"{"ratings": {}}"#) }
                if call == "DELETE /v1/assets" {
                    let ids = (body["asset_ids"] as? [String] ?? []).map { "\"\($0)\"" }.joined(separator: ",")
                    return (200, #"{"trashed": [\#(ids)], "not_found": [], "handed_over": []}"#)
                }
                if path.hasSuffix("/restore") { return (204, "") }
                let id = path.split(separator: "/").last!
                return (200, #"{"asset_id": "\#(id)", "library_id": "l1", "rel_path": "\#(id).jpg", "media_type": "image", "status": "described"}"#)
            }
            return (HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil,
                                    headerFields: ["Content-Type": "application/json"])!, Data(json.utf8))
        }
    }

    private let server = Server()

    override func tearDown() {
        MockURLProtocol.requestHandler = nil
        super.tearDown()
    }

    private func client() -> APIClient {
        MockURLProtocol.requestHandler = { [server] in server.answer($0) }
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [MockURLProtocol.self]
        return APIClient(baseURL: URL(string: "https://lumiverb.test")!, session: URLSession(configuration: config),
                         accessToken: "jwt")
    }

    private func library(_ id: String, _ role: String?) -> Library {
        let role = role.map { "\"\($0)\"" } ?? "null"
        return try! JSONDecoder().decode(Library.self, from: Data(
            #"{"libraryId": "\#(id)", "name": "\#(id)", "rootPath": "/p", "role": \#(role)}"#.utf8))
    }

    /// The viewer open on `open`, walking `ids`.
    private func viewing(_ ids: [String], open: String, faces: [String]? = nil) async -> BrowseState {
        let context = Context(client: client())
        context.libraries = [library("l1", "admin")]
        let state = BrowseState(appContext: context)
        state.displayedAssetIdsOverride = ids
        state.displayedFaceIdsOverride = faces
        await state.showInLightbox(open)
        return state
    }

    private let inProjects = (409, #"""
        {"error": {"code": "in_projects", "message": "1 clip is in projects", "details": {"assets_in_projects": 1,
         "projects": [{"project_id": "p1", "name": "Summer", "status": "active", "in_trash": false, "clips": 1}],
         "other_projects": 1}}}
        """#)

    // MARK: - Trash

    func testTrashOpensTheNextAndLeavesTheListsWithoutIt() async {
        let state = await viewing(["a", "b", "c"], open: "b")
        state.selectedAssetIds = ["a", "b"]
        await state.trashOpenClip()
        XCTAssertEqual(state.selectedAssetId, "c")
        XCTAssertEqual(state.assetDetail?.assetId, "c")
        XCTAssertEqual(state.displayedAssetIds, ["a", "c"])
        XCTAssertEqual(state.focusedIndex, 1)
        XCTAssertEqual(state.inSight(["a", "b", "c"], id: { $0 }), ["a", "c"])
        XCTAssertEqual(state.selectedAssetIds, ["a"])
        XCTAssertEqual(state.notice?.text, "Moved to the trash.")
        XCTAssertEqual(state.notice?.undoTrashOf, "b")
        let body = server.bodies("DELETE /v1/assets")[0]
        XCTAssertEqual(body["asset_ids"] as? [String], ["b"])
        XCTAssertEqual(body["reason"] as? String, "user")
        XCTAssertEqual(body["remove_from_projects"] as? Bool, false)
    }

    func testAfterTheLastComesTheOneBeforeItThenTheViewerCloses() async {
        let state = await viewing(["a", "b"], open: "b")
        await state.trashOpenClip()
        XCTAssertEqual(state.selectedAssetId, "a")
        XCTAssertEqual(state.focusedIndex, 0)
        await state.undoTrash(of: "b")
        XCTAssertEqual(state.selectedAssetId, "b")
        await state.trashOpenClip()
        await state.trashOpenClip()
        XCTAssertNil(state.selectedAssetId)
        XCTAssertEqual(state.notice?.undoTrashOf, "a")
    }

    func testNextFollowsTheDatesAGridShowsNotTheProjectsOrder() {
        let clips = [("old", "2026-05-01T12:00:00Z"), ("undated", nil), ("new", "2026-05-05T12:00:00Z"),
                     ("old too", "2026-05-01T09:00:00Z")]
        XCTAssertEqual(idsAsShownByDate(clips, dateString: { $0.1 }, assetId: { $0.0 }),
                       ["new", "old", "old too", "undated"])
    }

    func testAPhotoShownForSeveralFacesIsSkippedWhole() async {
        // One group's faces: two of them are on the same photo.
        let state = await viewing(["a", "a", "b", "c"], open: "a", faces: ["f1", "f2", "f3", "f4"])
        await state.trashOpenClip()
        XCTAssertEqual(state.selectedAssetId, "b")
        XCTAssertEqual(state.pendingHighlightFaceId, "f3")
        state.navigateLightbox(direction: 1)
        XCTAssertEqual(state.pendingHighlightFaceId, "f4")
    }

    func testAClipInProjectsIsAskedAboutFirst() async {
        server.answers["DELETE /v1/assets"] = inProjects
        let state = await viewing(["a", "b"], open: "a")
        await state.trashOpenClip()
        XCTAssertEqual(state.selectedAssetId, "a")
        XCTAssertTrue(state.trashedIds.isEmpty)
        XCTAssertNil(state.notice)
        XCTAssertEqual(state.trashAsk?.question,
                       "It's in Summer and 1 more you can't see. In the trash it's hidden there. "
                       + "Once it's deleted for good, it leaves those projects.")

        server.answers["DELETE /v1/assets"] = nil
        await state.trashOpenClip(removeFromProjects: true)
        XCTAssertNil(state.trashAsk)
        XCTAssertEqual(state.selectedAssetId, "b")
        XCTAssertEqual(server.bodies("DELETE /v1/assets").last?["remove_from_projects"] as? Bool, true)
        XCTAssertEqual(server.bodies("DELETE /v1/assets").last?["reason"] as? String, "user")
    }

    func testARefusalSaysWhyAndChangesNothing() async {
        server.answers["DELETE /v1/assets"] = (403, #"{"error": {"code": "forbidden", "message": "Editors only."}}"#)
        let state = await viewing(["a", "b"], open: "a")
        await state.trashOpenClip()
        XCTAssertEqual(state.selectedAssetId, "a")
        XCTAssertTrue(state.trashedIds.isEmpty)
        XCTAssertEqual(state.notice?.text, "Couldn't move it to the trash: Editors only.")
        XCTAssertNil(state.notice?.undoTrashOf)
        XCTAssertFalse(state.isTrashing)
    }

    func testUndoPutsItBackInPlaceAndShowsIt() async {
        let state = await viewing(["a", "b", "c"], open: "b")
        await state.trashOpenClip()
        await state.undoTrash(of: "b")
        XCTAssertTrue(server.calls.contains("POST /v1/assets/b/restore"))
        XCTAssertEqual(state.selectedAssetId, "b")
        XCTAssertEqual(state.displayedAssetIds, ["a", "b", "c"])
        XCTAssertEqual(state.notice?.text, "Back out of the trash.")
    }

    func testUndoAfterTheViewerClosedLeavesItClosed() async {
        let state = await viewing(["a"], open: "a")
        await state.trashOpenClip()
        await state.undoTrash(of: "a")
        XCTAssertNil(state.selectedAssetId)
        XCTAssertTrue(state.trashedIds.isEmpty)
    }

    func testAnUndoThatFailsCanBeTriedAgain() async {
        let state = await viewing(["a", "b"], open: "a")
        await state.trashOpenClip()
        server.answers["POST /v1/assets/a/restore"] = (500, #"{"error": {"code": "error", "message": "Try later."}}"#)
        await state.undoTrash(of: "a")
        XCTAssertEqual(state.trashedIds, ["a"])
        XCTAssertEqual(state.notice?.text, "Couldn't undo: Try later.")
        XCTAssertEqual(state.notice?.undoTrashOf, "a")
        // Another clip took its place: trying again can't help.
        server.answers["POST /v1/assets/a/restore"] = (409, #"{"error": {"code": "path_taken", "message": "Taken."}}"#)
        await state.undoTrash(of: "a")
        XCTAssertEqual(state.notice?.text, "Couldn't undo: Taken.")
        XCTAssertNil(state.notice?.undoTrashOf)
    }

    func testOneTheServerListsAgainIsBackInSight() async {
        let state = await viewing(["a", "b"], open: "a")
        await state.trashOpenClip()
        state.listed(["a", "b"])
        XCTAssertEqual(state.displayedAssetIds, ["a", "b"])
    }

    func testTheQuestionNamesProjects() throws {
        func question(_ names: [(String, String, Bool)], other: Int) throws -> String {
            let projects = names.map { #"{"name": "\#($0.0)", "status": "\#($0.1)", "inTrash": \#($0.2)}"# }
            return try JSONDecoder().decode(ProjectUsage.self, from: Data(
                #"{"projects": [\#(projects.joined(separator: ","))], "otherProjects": \#(other)}"#.utf8)).question
        }
        let rest = "In the trash it's hidden there. Once it's deleted for good, it leaves "
        XCTAssertEqual(try question([("Summer", "active", false)], other: 0), "It's in Summer. \(rest)that project.")
        XCTAssertEqual(try question([], other: 1), "It's in 1 project you can't see. \(rest)that project.")
        XCTAssertEqual(try question([], other: 2), "It's in 2 projects you can't see. \(rest)those projects.")
        XCTAssertEqual(try question([("A", "archived", false), ("B", "active", true)], other: 0),
                       "It's in A (archived) and B (in the trash). \(rest)those projects.")
        XCTAssertEqual(try question([("A", "active", false), ("B", "active", false), ("C", "active", false),
                                     ("D", "active", false), ("E", "active", false)], other: 1),
                       "It's in A, B, C and 3 more, including 1 you can't see. \(rest)those projects.")
    }

    // MARK: - Who

    func testWhoIsOfferedWhat() async {
        // account role, role on the clip's library, read-only session -> Add to, Trash
        let cases: [(String?, String?, Bool, Bool, BrowseState.TrashButton)] = [
            ("viewer", "viewer", true, false, .hidden),   // the demo
            ("viewer", "viewer", false, false, .hidden),
            ("viewer", nil, false, false, .hidden),
            ("viewer", "admin", false, false, .ready),    // a library's admin
            ("viewer", "editor", false, false, .ready),
            ("editor", "editor", false, true, .ready),
            ("editor", "viewer", false, true, .hidden),   // only looks at this library
            ("editor", nil, false, true, .ready),
            ("admin", "admin", false, true, .ready),
            (nil, nil, false, false, .hidden),
        ]
        for (account, role, readsOnly, adds, trash) in cases {
            let context = Context(client: client())
            context.accountRole = account
            context.readsOnly = readsOnly
            context.libraries = [library("l1", role)]
            let state = BrowseState(appContext: context)
            await state.showInLightbox("a")
            let what = "\(account ?? "-") \(role ?? "-") \(readsOnly)"
            XCTAssertEqual(state.canAddToProjects, adds, what)
            XCTAssertEqual(state.trashButton, trash, what)
        }
    }

    func testTrashFollowsTheOpenClipsLibraryNotTheOneBrowsed() async {
        let context = Context(client: client())
        context.accountRole = "viewer"
        context.libraries = [library("l1", "viewer"), library("l2", "admin")]
        let state = BrowseState(appContext: context)
        state.selectedLibraryId = "l2"
        await state.showInLightbox("a") // in l1
        XCTAssertEqual(state.trashButton, .hidden)
    }

    func testTrashKeepsItsPlaceWhileASwipedToClipsDetailsAreOnTheirWay() async {
        // "c" isn't a swipe from "a", so nothing of it was asked for ahead.
        let state = await viewing(["a", "b", "c"], open: "a")
        await state.aheadTask?.value
        XCTAssertEqual(state.trashButton, .ready)

        state.turnLightbox(to: "c")
        // Before anything else runs: not known yet.
        XCTAssertNil(state.assetDetail)
        XCTAssertEqual(state.trashButton, .waiting,
                       "there, and not to be tapped. Hidden here, the bar lost a button for a moment at every swipe")

        for _ in 0..<500 where state.assetDetail == nil {
            try? await Task.sleep(for: .milliseconds(10))
        }
        XCTAssertEqual(state.trashButton, .ready)

        // Closing: the bar is on screen until the viewer has gone.
        state.closeLightbox()
        XCTAssertEqual(state.trashButton, .waiting)
        XCTAssertNil(state.clipDetail.shown, "the next clip opened isn't drawn from this one")
    }

    // MARK: - The heart

    /// Everything the viewer asked for has been answered, so nothing arrives
    /// after the test has taken its server away.
    private func settled(_ state: BrowseState) async {
        await state.turnTask?.value
        await state.aheadTask?.value
    }

    private let favorite = #"{"favorite": true, "stars": 0, "color": null}"#

    func testTheHeartOfTheClipASwipeLeadsToIsRightAsItComesIn() async {
        server.answers["POST /v1/assets/ratings/lookup"] = (200, #"{"ratings": {"b": \#(favorite)}}"#)
        let state = await viewing(["a", "b"], open: "a")
        await state.aheadTask?.value
        XCTAssertFalse(state.currentRating.favorite)
        XCTAssertEqual(server.bodies("POST /v1/assets/ratings/lookup").first?["asset_ids"] as? [String], ["a", "b"],
                       "asked with the open clip's, in the one request")

        state.turnLightbox(to: "b")
        // With the swipe. An empty heart here that fills a moment later is the blink.
        XCTAssertTrue(state.knowsRating)
        XCTAssertTrue(state.currentRating.favorite)
        XCTAssertEqual(state.assetDetail?.assetId, "b")
        XCTAssertEqual(state.trashButton, .ready)
        await settled(state)
    }

    func testAHeartNotKnownYetIsDrawnAsItWasAndCannotBeTapped() async {
        server.answers["POST /v1/assets/ratings/lookup"] = (200, #"{"ratings": {"a": \#(favorite)}}"#)
        let state = await viewing(["a", "b", "c"], open: "a")
        await state.aheadTask?.value
        XCTAssertTrue(state.currentRating.favorite)

        state.turnLightbox(to: "c")
        XCTAssertFalse(state.knowsRating, "c's own isn't here")
        XCTAssertTrue(state.currentRating.favorite, "drawn as the heart was, until c's comes")

        for _ in 0..<500 where !state.knowsRating {
            try? await Task.sleep(for: .milliseconds(10))
        }
        XCTAssertFalse(state.currentRating.favorite, "c's own: changed once, by what the server said")
        await settled(state)
    }

    func testASaveAnsweredAfterSwipingOnIsNotTheNextClipsHeart() async {
        server.answers["PUT /v1/assets/a/rating"] = (200, #"{"asset_id": "a", "favorite": true, "stars": 0, "color": null}"#)
        server.lookupOnceRated = (200, #"{"ratings": {"a": \#(favorite)}}"#)
        let state = await viewing(["a", "b"], open: "a")
        await state.aheadTask?.value

        var tapped = state.currentRating
        tapped.favorite = true
        state.currentRating = tapped
        state.updateCurrentRating(RatingUpdateBody(favorite: true))
        // Swiped on before the save is answered: we hold the main actor.
        state.turnLightbox(to: "b")
        XCTAssertFalse(state.currentRating.favorite)

        for _ in 0..<500 where !server.calls.contains("PUT /v1/assets/a/rating") {
            try? await Task.sleep(for: .milliseconds(10))
        }
        try? await Task.sleep(for: .milliseconds(100))
        XCTAssertFalse(state.currentRating.favorite, "a's answer isn't b's heart")

        state.turnLightbox(to: "a")
        XCTAssertTrue(state.currentRating.favorite, "and a has it")
        await settled(state)
    }

    /// A clip that comes in known is asked about again all the same, so a
    /// heart tapped right after a swipe has an older answer on its way.
    func testATapIsNotUndoneByAnAnswerFromBeforeIt() async {
        server.answers["PUT /v1/assets/b/rating"] = (200, #"{"asset_id": "b", "favorite": true, "stars": 0, "color": null}"#)
        server.lookupOnceRated = (200, #"{"ratings": {"b": \#(favorite)}}"#)
        let state = await viewing(["a", "b"], open: "a")
        await state.aheadTask?.value
        state.turnLightbox(to: "b")
        let notAFavorite: [String: Rating] = [:]

        // A lookup is sent, and the heart is tapped before its answer.
        let sentBeforeTheTap = state.ratingsAsked
        var tapped = state.currentRating
        tapped.favorite = true
        state.currentRating = tapped
        state.learn(lookedUp: notAFavorite, of: ["b"], asked: sentBeforeTheTap)
        XCTAssertTrue(state.currentRating.favorite, "the heart went out, to come back when the save was answered")

        // One answered while the save is under way: from before it, for all the app can tell.
        state.updateCurrentRating(RatingUpdateBody(favorite: true))
        let sentBeforeTheSaveWasAnswered = state.ratingsAsked
        state.learn(lookedUp: notAFavorite, of: ["b"], asked: sentBeforeTheSaveWasAnswered)
        XCTAssertTrue(state.currentRating.favorite)

        // The same one, answered after the save was.
        for _ in 0..<500 where !server.calls.contains("PUT /v1/assets/b/rating") {
            try? await Task.sleep(for: .milliseconds(10))
        }
        try? await Task.sleep(for: .milliseconds(100))
        state.learn(lookedUp: notAFavorite, of: ["b"], asked: sentBeforeTheSaveWasAnswered)
        XCTAssertTrue(state.currentRating.favorite)

        // One sent since then is the server's word again.
        state.learn(lookedUp: notAFavorite, of: ["b"], asked: state.ratingsAsked)
        XCTAssertFalse(state.currentRating.favorite)
        await settled(state)
    }

    /// Tap the open clip's heart, and wait until the app has said how the save went.
    private func tapHeart(_ state: BrowseState) async {
        var tapped = state.currentRating
        tapped.favorite.toggle()
        state.currentRating = tapped
        state.updateCurrentRating(RatingUpdateBody(favorite: tapped.favorite))
        for _ in 0..<500 where state.notice == nil {
            try? await Task.sleep(for: .milliseconds(10))
        }
    }

    func testAHeartThatCouldNotBeSavedGoesBackAndSaysSo() async {
        let state = await viewing(["a", "b"], open: "a")
        await state.aheadTask?.value
        // Neither a save nor a lookup gets through: a phone with no way to the server.
        server.answers["PUT /v1/assets/a/rating"] = (503, "{}")
        server.answers["POST /v1/assets/ratings/lookup"] = (503, "{}")
        await tapHeart(state)
        XCTAssertFalse(state.currentRating.favorite, "the server can't be asked, and the heart went on looking saved")
        XCTAssertEqual(state.notice?.isProblem, true)
        XCTAssertTrue(state.notice?.text.hasPrefix("Couldn't save the favorite: ") == true, state.notice?.text ?? "nothing")
        XCTAssertNil(state.error, "that one is for a page that didn't load")
        XCTAssertEqual(server.calls.filter { $0 == "PUT /v1/assets/a/rating" }.count, 2, "tried again before giving up")
        await settled(state)
    }

    func testAHeartThatCouldNotBeSavedGoesBackToAnEarlierTapThatWas() async {
        let state = await viewing(["a", "b"], open: "a")
        await state.aheadTask?.value
        server.answers["PUT /v1/assets/a/rating"] = (200, #"{"asset_id": "a", "favorite": true, "stars": 0, "color": null}"#)
        var tapped = state.currentRating
        tapped.favorite = true
        state.currentRating = tapped
        state.updateCurrentRating(RatingUpdateBody(favorite: true))
        try? await Task.sleep(for: .milliseconds(200))

        server.answers["PUT /v1/assets/a/rating"] = (503, "{}")
        server.answers["POST /v1/assets/ratings/lookup"] = (503, "{}")
        await tapHeart(state)
        XCTAssertTrue(state.currentRating.favorite)
        await settled(state)
    }

    func testAHeartThatFailsAfterSwipingOnIsPutBackOnItsOwnClipOnly() async {
        let state = await viewing(["a", "b"], open: "a")
        await state.aheadTask?.value
        server.answers["PUT /v1/assets/a/rating"] = (503, "{}")
        var tapped = state.currentRating
        tapped.favorite = true
        state.currentRating = tapped
        state.updateCurrentRating(RatingUpdateBody(favorite: true))
        state.turnLightbox(to: "b")
        for _ in 0..<500 where state.notice == nil {
            try? await Task.sleep(for: .milliseconds(10))
        }
        XCTAssertEqual(state.notice?.isProblem, true, "said, though another clip is open by now")
        await settled(state)
        state.turnLightbox(to: "a")
        XCTAssertFalse(state.currentRating.favorite)
        await settled(state)
    }

    func testAHeartIsNotTappedBeforeItsOwnClipsIsKnown() async {
        server.answers["POST /v1/assets/ratings/lookup"] = (200, #"{"ratings": {"a": \#(favorite)}}"#)
        let state = await viewing(["a", "b", "c"], open: "a")
        await state.aheadTask?.value
        state.turnLightbox(to: "c")
        // The Mac's F key: what's drawn is still a's heart, so this would take c's away.
        var tapped = state.currentRating
        tapped.favorite.toggle()
        state.currentRating = tapped
        state.updateCurrentRating(RatingUpdateBody(favorite: tapped.favorite))
        await settled(state)
        XCTAssertFalse(server.calls.contains("PUT /v1/assets/c/rating"))
    }

    func testARatingFromAGridsMenuSaysWhenItFails() async {
        let state = await viewing(["a", "b"], open: "a")
        await settled(state)
        state.closeLightbox()
        server.answers["PUT /v1/assets/b/rating"] = (503, "{}")
        for (body, said) in [(RatingUpdateBody(favorite: true), "favorite"), (RatingUpdateBody(stars: 3), "stars"),
                             (RatingUpdateBody(color: .clear), "color")] {
            state.notice = nil
            let saved = await state.saveRating(body, of: "b")
            XCTAssertNil(saved)
            XCTAssertTrue(state.notice?.text.hasPrefix("Couldn't save the \(said): ") == true, state.notice?.text ?? "nothing")
        }
        server.answers["PUT /v1/assets/b/rating"] = (200, #"{"asset_id": "b", "favorite": true, "stars": 0, "color": null}"#)
        state.notice = nil
        let saved = await state.saveRating(RatingUpdateBody(favorite: true), of: "b")
        XCTAssertEqual(saved?.favorite, true)
        XCTAssertNil(state.notice)
    }

    // MARK: - The Mac's face boxes

    private func faces(_ id: String) -> String {
        #"{"faces": [{"face_id": "\#(id)", "bounding_box": {"x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2}, "detection_confidence": 0.9}]}"#
    }

    func testFaceBoxesAreTheOpenPhotosOnly() async {
        server.answers["GET /v1/assets/a/faces"] = (200, faces("on-a"))
        server.answers["GET /v1/assets/b/faces"] = (200, faces("on-b"))
        let boxes = LightboxFacesViewModel(client: client())
        await boxes.loadFaces(forAsset: "a")
        XCTAssertEqual(boxes.faces.map(\.faceId), ["on-a"])

        // On to b: a's boxes go at once, not when b's come.
        let next = Task { await boxes.loadFaces(forAsset: "b") }
        while boxes.onPhoto.subject != "b" { await Task.yield() }
        XCTAssertEqual(boxes.faces.map(\.faceId), [], "a's boxes over b: tapped there, a name went to a face on a")
        await next.value
        XCTAssertEqual(boxes.faces.map(\.faceId), ["on-b"])
    }

    func testFacesThatComeLateAreDropped() async {
        server.answers["GET /v1/assets/a/faces"] = (200, faces("on-a"))
        server.answers["GET /v1/assets/b/faces"] = (200, faces("on-b"))
        let boxes = LightboxFacesViewModel(client: client())
        // Both asked for, a first: whichever answers last, b is open.
        let first = Task { await boxes.loadFaces(forAsset: "a") }
        while boxes.onPhoto.subject != "a" { await Task.yield() }
        await boxes.loadFaces(forAsset: "b")
        await first.value
        XCTAssertEqual(boxes.faces.map(\.faceId), ["on-b"])
    }

    // MARK: - Add to projects

    private func project(_ id: String, _ name: String, count: Int) -> String {
        #"{"project_id": "\#(id)", "name": "\#(name)", "visibility": "private", "ownership": "own", "sort_order": "manual", "asset_count": \#(count), "created_at": "2026-01-01", "updated_at": "2026-01-01"}"#
    }

    private func projects() async -> CollectionsState {
        let state = CollectionsState(client: client())
        server.answers["GET /v1/projects"] = (200, #"{"items": [\#(project("p1", "Summer", count: 1)), \#(project("p2", "Prints", count: 4))]}"#)
        server.answers["GET /v1/projects/p1"] = (200, project("p1", "Summer", count: 2))
        server.answers["GET /v1/projects/p2"] = (200, project("p2", "Prints", count: 5))
        server.answers["POST /v1/projects/p1/assets"] = (200, #"{"added": 1}"#)
        server.answers["POST /v1/projects/p2/assets"] = (200, #"{"added": 1}"#)
        await state.loadCollections()
        XCTAssertEqual(state.collections.count, 2)
        return state
    }

    func testAddingSaysWhereAndCountsAgain() async {
        let state = await projects()
        let result = await state.add(assetIds: ["a"], to: ["p2", "p1"])
        XCTAssertEqual(result, .init(done: "Added to Summer and Prints."))
        XCTAssertEqual(state.collections.map(\.assetCount), [2, 5])
    }

    func testOneThatRefusesIsNamedAndTheOtherIsStillDone() async {
        let state = await projects()
        server.answers["POST /v1/projects/p2/assets"] = (404, #"{"error": {"code": "not_found", "message": "Project not found"}}"#)
        let result = await state.add(assetIds: ["a"], to: ["p1", "p2"])
        XCTAssertEqual(result, .init(done: "Added to Summer.", problem: "Couldn't add to Prints: Project not found",
                                     refused: ["p2"]))
    }

    func testAddedStaysAddedWhenTheCountCantBeRead() async {
        let state = await projects()
        server.answers["GET /v1/projects/p1"] = (500, "{}")
        let result = await state.add(assetIds: ["a"], to: ["p1"])
        XCTAssertEqual(result, .init(done: "Added to Summer."))
    }

    func testAlreadyThereSaysSo() async {
        let state = await projects()
        server.answers["POST /v1/projects/p1/assets"] = (200, #"{"added": 0}"#)
        let result = await state.add(assetIds: ["a"], to: ["p1", "p2"])
        XCTAssertEqual(result.done, "Added to Prints. Already in Summer.")
        XCTAssertNil(result.problem)
    }

    // MARK: - Share

    private func shared(_ id: String, _ name: String, count: Int) -> String {
        project(id, name, count: count).replacingOccurrences(of: "private", with: "shared")
    }

    func testSharingClipsMakesAProjectEveryoneCanOpen() async throws {
        let state = await projects()
        server.answers["POST /v1/projects"] = (201, shared("p3", "Dec 19, 2026", count: 2))
        let made = try await state.share(["a", "b"], as: "Dec 19, 2026")
        let asked = try XCTUnwrap(server.bodies("POST /v1/projects").last)
        XCTAssertEqual(asked["name"] as? String, "Dec 19, 2026")
        XCTAssertEqual(asked["visibility"] as? String, "shared")
        XCTAssertEqual(asked["sort_order"] as? String, "taken_at")
        XCTAssertEqual(asked["asset_ids"] as? [String], ["a", "b"])
        XCTAssertEqual(state.collections.map(\.projectId), ["p3", "p1", "p2"], "listed at once")
        XCTAssertEqual(ClipLink.project(server: URL(string: "https://photos.example")!, made).absoluteString,
                       "https://photos.example/projects/p3")
    }

    func testSharingOnesOwnProjectChangesOnlyWhoSeesIt() async throws {
        let state = await projects()
        server.answers["PATCH /v1/projects/p2"] = (200, shared("p2", "Prints", count: 4))
        _ = try await state.change(state.collections[1], to: .shared)
        XCTAssertEqual(server.bodies("PATCH /v1/projects/p2").map { $0 as? [String: String] }, [["visibility": "shared"]])
        XCTAssertEqual(state.collections.map(\.parsedVisibility), [.private, .shared])
    }

    // MARK: - Public

    private func refusal(_ code: String, _ message: String) -> (Int, String) {
        (400, #"{"error": {"code": "\#(code)", "message": "\#(message)"}}"#)
    }

    func testMakingItPublicAsksForThePasswordTheServerWants() async throws {
        let state = await projects()
        let prints = state.collections[1]
        server.answers["PATCH /v1/projects/p2"] = refusal("password_needed", "Type your password to do this.")
        do {
            _ = try await state.change(prints, to: .public)
            XCTFail("it asks first")
        } catch APIError.passwordNeeded {}
        server.answers["PATCH /v1/projects/p2"] = refusal("wrong_password", "That isn't your current password.")
        do {
            _ = try await state.change(prints, to: .public, password: "guess")
            XCTFail("not theirs")
        } catch APIError.wrongPassword {}
        XCTAssertEqual(state.collections.map(\.parsedVisibility), [.private, .private], "nothing changed yet")

        server.answers["PATCH /v1/projects/p2"] =
            (200, project("p2", "Prints", count: 4).replacingOccurrences(of: "private", with: "public"))
        let changed = try await state.change(prints, to: .public, password: "theirs")
        XCTAssertEqual(server.bodies("PATCH /v1/projects/p2").map { $0 as? [String: String] }, [
            ["visibility": "public"],
            ["visibility": "public", "current_password": "guess"],
            ["visibility": "public", "current_password": "theirs"],
        ])
        XCTAssertEqual(state.collections.map(\.parsedVisibility), [.private, .public])
        XCTAssertEqual(ClipLink.project(server: URL(string: "https://photos.example")!, changed).absoluteString,
                       "https://photos.example/public/projects/p2", "the page anyone can open")
        XCTAssertFalse(state.remembersPassword, "no session to keep it in")
    }

    func testDontAskAgainGoesOnWithASessionThatIsntAsked() async throws {
        let client = client()
        let store = InMemoryTokenStore()
        let auth = AuthManager(client: client, tokenStore: store)
        server.answers["GET /v1/server"] = (200, #"{"product": "lumiverb", "api": 1, "oldest_api": 1}"#)
        server.answers["POST /v1/auth/login"] = (200, #"{"access_token": "first", "token_type": "bearer", "expires_in": 3600}"#)
        try await auth.login(email: "a@b.test", password: "theirs")
        let state = CollectionsState(client: client, auth: auth)
        XCTAssertTrue(state.remembersPassword)
        server.answers["GET /v1/projects"] = (200, #"{"items": [\#(project("p2", "Prints", count: 4))]}"#)
        await state.loadCollections()

        // Another's password: nothing's made public, and the session goes on as it was.
        server.answers["POST /v1/me/password/remember"] = refusal("wrong_password", "That isn't your current password.")
        do {
            try await state.rememberPassword("guess")
            XCTFail("not theirs")
        } catch APIError.wrongPassword {}
        XCTAssertEqual(try store.read(key: auth.tokenKey), "first")

        server.answers["POST /v1/me/password/remember"] = (200, #"{"access_token": "second", "token_type": "bearer", "expires_in": 3600}"#)
        server.answers["PATCH /v1/projects/p2"] =
            (200, project("p2", "Prints", count: 4).replacingOccurrences(of: "private", with: "public"))
        try await state.rememberPassword("theirs")
        _ = try await state.change(state.collections[0], to: .public)
        XCTAssertEqual(server.bodies("POST /v1/me/password/remember").last as? [String: String], ["current_password": "theirs"])
        XCTAssertEqual(server.bearers("PATCH /v1/projects/p2"), ["Bearer second"], "the session that isn't asked")
        XCTAssertEqual(try store.read(key: auth.tokenKey), "second", "kept for the next time the app opens")
    }

    func testOnlyAnAccountsAdminIsOfferedPublic() {
        for (role, readsOnly, offered) in [("admin", false, true), ("admin", true, false), ("editor", false, false),
                                           ("viewer", false, false), (nil, false, false)] as [(String?, Bool, Bool)] {
            let context = Context(client: client())
            context.accountRole = role
            context.readsOnly = readsOnly
            context.libraries = [library("l1", "admin")] // a library's admin isn't the account's
            XCTAssertEqual(BrowseState(appContext: context).canMakePublic, offered, "\(role ?? "-") \(readsOnly)")
        }
    }

    func testOneThatCantBeSharedSaysWhy() async {
        let state = await projects()
        server.answers["POST /v1/projects"] = (422, #"{"error": {"code": "too_many", "message": "Too many clips"}}"#)
        do {
            _ = try await state.share(["a", "b"], as: "x")
            XCTFail("it was refused")
        } catch {
            XCTAssertEqual(APIError.said(error), "Too many clips")
        }
        XCTAssertEqual(state.collections.count, 2)
    }
}
