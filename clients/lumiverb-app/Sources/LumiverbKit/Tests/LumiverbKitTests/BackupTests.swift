import CryptoKit
import Foundation
import XCTest
@testable import LumiverbKit

final class BlockHashTests: XCTestCase {
    private func whole(_ data: Data) -> String {
        var hash = BlockHash()
        hash.update(data)
        return hash.finish()
    }

    /// The server's test has the same three (tests/test_phone_backup.py): the two sides must agree to the byte.
    func testTheHashIsTheServers() {
        XCTAssertEqual(whole(Data("lumiverb".utf8)), "c5c95644f7a86e12d95eba25eb64b361c8a63f7569be3ecc669330e43910d654")
        XCTAssertEqual(whole(Data((0..<(BlockHash.block + 1000)).map { UInt8(truncatingIfNeeded: $0 &* 31) })),
                       "1c20c8fc72f9c72752efa136202126432758ffbef1068e2e0317f1bfd7e8cc3e")
        XCTAssertEqual(whole(Data(count: BlockHash.block)),
                       "b12afdbdd738c61e47acbf38d93b350c7c5e555bae5762d122d8eeb54a82aa2a")
    }

    func testAFileOfOneBlockIsHashedTwice() {
        let once = Data(SHA256.hash(data: Data("lumiverb".utf8)))
        XCTAssertEqual(whole(Data("lumiverb".utf8)), SHA256.hash(data: once).map { String(format: "%02x", $0) }.joined())
    }

    func testHowTheBytesCameMakesNoDifference() {
        let data = Data((0..<(BlockHash.block + 1000)).map { UInt8(truncatingIfNeeded: $0 &* 31) })
        var hash = BlockHash()
        for from in stride(from: 0, to: data.count, by: 700_001) {
            hash.update(data[from..<min(from + 700_001, data.count)])
        }
        XCTAssertEqual(hash.finish(), whole(data))
        XCTAssertEqual(hash.size, data.count)
    }

    func testABlockThatEndsExactlyAddsNoEmptyOne() {
        let data = Data(count: BlockHash.block)
        let once = Data(SHA256.hash(data: data))
        XCTAssertEqual(whole(data), SHA256.hash(data: once).map { String(format: "%02x", $0) }.joined())
    }
}

final class BackupKindsTests: XCTestCase {
    func testPhotosOffTurnsLivePhotosOffAndBringsItBackAsItWas() {
        var kinds = BackupKinds()
        kinds.photos = false
        XCTAssertFalse(kinds.livePhotosOn)
        kinds.photos = true
        XCTAssertTrue(kinds.livePhotosOn)
        kinds.livePhotos = false
        kinds.photos = false
        kinds.photos = true
        XCTAssertFalse(kinds.livePhotosOn)
    }

    func testLivePhotosOffSendsTheStillWithoutItsMovingPart() {
        let all: [BackupPart] = [.photo, .liveVideo, .adjustments]
        XCTAssertEqual(BackupKinds().parts(all, of: .photo), all)
        XCTAssertEqual(BackupKinds(livePhotos: false).parts(all, of: .photo), [.photo, .adjustments])
        XCTAssertEqual(BackupKinds(photos: false).parts(all, of: .photo), [])
    }

    func testScreenshotsAndVideosHaveSwitchesOfTheirOwn() {
        let kinds = BackupKinds(photos: false, videos: true, screenshots: true)
        XCTAssertTrue(kinds.takes(.screenshot))
        XCTAssertTrue(kinds.takes(.video))
        XCTAssertFalse(BackupKinds(screenshots: false).takes(.screenshot))
    }

    func testEachKindIsCountedAndALivePhotoIsAPhotoToo() {
        func item(_ id: String, _ kind: BackupKind, video: Bool = false, live: Bool = false) -> BackupItem {
            BackupItem(id: id, kind: kind, isVideo: video, isLive: live, takenAt: nil, bytes: 0)
        }
        let counts = BackupKindCounts([item("1", .photo), item("2", .photo, live: true), item("3", .video, video: true),
                                       item("4", .screenshot), item("5", .screenshot, video: true)])
        XCTAssertEqual([counts.photos, counts.livePhotos, counts.videos, counts.screenshots], [2, 1, 1, 2])
        XCTAssertEqual(BackupKindCounts([]).photos, 0)
    }
}

final class BackupQueueTests: XCTestCase {
    private func item(_ id: String, video: Bool = false, day: Double = 0, bytes: Int = 1) -> BackupItem {
        BackupItem(id: id, kind: video ? .video : .photo, isVideo: video,
                   takenAt: Date(timeIntervalSince1970: day * 86_400), bytes: bytes)
    }

    func testPhotosGoNewestFirstThenVideosSmallestFirst() {
        let items = [item("long", video: true, day: 9, bytes: 900), item("old", day: 1), item("new", day: 5),
                     item("short", video: true, day: 2, bytes: 10)]
        XCTAssertEqual(BackupQueue().next(items, safe: []).map(\.id), ["new", "old", "short", "long"])
        XCTAssertEqual(BackupQueue().next(items, safe: ["new", "short"]).map(\.id), ["old", "long"])
    }

    func testTheVideoWithTheLeastLeftGoesFirst() {
        let items = [item("short", video: true, bytes: 300), item("half", video: true, bytes: 800),
                     item("nearly", video: true, bytes: 2000), item("photo")]
        XCTAssertEqual(BackupQueue().next(items, safe: [], shares: ["half": 0.5, "nearly": 0.9]).map(\.id),
                       ["photo", "nearly", "short", "half"])
    }

    func testThosePressedGoFirstInTheOrderTheyWerePressed() {
        var queue = BackupQueue()
        queue.press(.sendNext, on: "long")
        queue.press(.sendNext, on: "old")
        queue.press(.sendNext, on: "long")
        let items = [item("new", day: 5), item("old", day: 1), item("long", video: true, bytes: 900)]
        XCTAssertEqual(queue.next(items, safe: []).map(\.id), ["long", "old", "new"])
    }

    func testWhatAPressDoesInEachState() {
        XCTAssertEqual(BackupStatus.working(0.5).press, .pause)
        XCTAssertEqual(BackupStatus.paused(0.5).press, .resume)
        XCTAssertEqual(BackupStatus.failed("no").press, .retry)
        XCTAssertEqual(BackupStatus.waiting.press, .sendNext)
        XCTAssertNil(BackupStatus.done.press)
        XCTAssertFalse(BackupStatus.done.canSkip)
        XCTAssertTrue(BackupStatus.failed("no").canSkip)
    }

    func testPausedFailedAndSkippedOnesWaitForThePerson() {
        var queue = BackupQueue()
        queue.press(.pause, on: "a")
        queue.fail("b", "It keeps changing.")
        queue.skip("c")
        let items = ["a", "b", "c", "d"].map { item($0) }
        XCTAssertEqual(queue.next(items, safe: []).map(\.id), ["d"])
        XCTAssertEqual(queue.status(of: "a", safe: false, share: 0.4, sending: true), .paused(0.4))
        XCTAssertEqual(queue.status(of: "b", safe: false, share: 0, sending: false), .failed("It keeps changing."))
        XCTAssertEqual(queue.status(of: "c", safe: false, share: 0, sending: false), .skipped)
        queue.press(.resume, on: "a")
        queue.press(.retry, on: "b")
        queue.press(.backUpAfterAll, on: "c")
        XCTAssertEqual(queue.next(items, safe: []).map(\.id), ["a", "b", "c", "d"])
    }

    func testWhatTheServerCallsSafeIsDoneWhateverWasPressed() {
        var queue = BackupQueue()
        queue.press(.pause, on: "a")
        XCTAssertEqual(queue.status(of: "a", safe: true, share: 1, sending: false), .done)
    }
}

final class PieceSizeTests: XCTestCase {
    func testAWeakSignalGetsSmallPieces() async {
        let piece = PieceSize()
        for _ in 0..<5 {
            let bytes = await piece.bytes
            await piece.sent(bytes, in: Double(bytes) / 50_000) // 50 kB a second
        }
        let bytes = await piece.bytes
        XCTAssertEqual(Double(bytes), 200_000, accuracy: 2)
    }

    func testAFastConnectionSoonHasTheBiggest() async {
        let piece = PieceSize()
        for _ in 0..<2 { await piece.sent(await piece.bytes, in: 0.05) }
        let bytes = await piece.bytes
        XCTAssertEqual(bytes, PieceSize.biggest)
    }

    func testAlmostNothingStillSendsSomething() async {
        let piece = PieceSize()
        await piece.sent(PieceSize.first, in: 600)
        let bytes = await piece.bytes
        XCTAssertEqual(bytes, PieceSize.smallest)
    }

    func testOneCutShortStartsOverAndNeverGrowsIt() async {
        let piece = PieceSize()
        for _ in 0..<2 { await piece.sent(await piece.bytes, in: 0.05) }
        await piece.startOver()
        var bytes = await piece.bytes
        XCTAssertEqual(bytes, PieceSize.first)
        await piece.sent(PieceSize.first, in: 600)
        await piece.startOver()
        bytes = await piece.bytes
        XCTAssertEqual(bytes, PieceSize.smallest)
    }

    func testTheLittleLeftOfAFileSaysNothing() async {
        let piece = PieceSize()
        await piece.sent(1_000, in: 0.5)
        let bytes = await piece.bytes
        XCTAssertEqual(bytes, PieceSize.first)
    }
}

final class PhoneBackupClientTests: XCTestCase {
    func testWhatEachRefusalMeansForTheFile() {
        let say = PhoneBackupClient.problem
        XCTAssertEqual(say(409, "sent_elsewhere", "x"), .askAgain)
        XCTAssertEqual(say(409, "upload_gap", "x"), .askAgain)
        XCTAssertEqual(say(503, "library_away", "The drive isn't connected."), .notNow("The drive isn't connected."))
        XCTAssertEqual(say(507, "drive_full", "Full."), .notNow("Full."))
        XCTAssertEqual(say(422, "kind_not_kept", "Not this kind."), .refused("Not this kind."))
        XCTAssertEqual(say(401, "unauthorized", "x"), .setUpAgain)
        XCTAssertEqual(say(502, nil, nil), .unreachable)
        XCTAssertEqual(say(404, nil, nil), .unreachable) // a web page from something in front of it
    }

    func testTheDateGoesWithThePhonesOffset() throws {
        let file = FileToSend(photo: "p1", file: .liveVideo, name: "IMG_1.MOV", size: 5,
                              takenAt: Date(timeIntervalSince1970: 1_798_776_000), zone: TimeZone(secondsFromGMT: -18_000)!,
                              sha: "ab")
        let said = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(file)) as? [String: Any])
        XCTAssertEqual(said["file"] as? String, "live_video")
        XCTAssertEqual(said["taken_at"] as? String, "2026-12-31T23:00:00-05:00")
    }
}

final class PhoneSetUpTests: XCTestCase {
    private let now = URL(string: "http://studio:6464")!

    func testTheNameThatWorksNowIsTriedFirst() {
        let found = PhoneSetUp.candidates(now: now, addresses: ["https://studio.local:6465", "https://studio:6465"], port: 6465)
        XCTAssertEqual(found.map(\.absoluteString), ["https://studio:6465", "https://studio.local:6465"])
    }

    func testAServerWithoutHTTPSHasNoneToTry() {
        XCTAssertEqual(PhoneSetUp.candidates(now: now, addresses: [], port: 6465), [])
    }

    func testOnlyTheMachineItselfGoesWithoutHTTPS() {
        XCTAssertTrue(PhoneSetUp.isThisMachine(URL(string: "http://localhost:6464")!))
        XCTAssertFalse(PhoneSetUp.isThisMachine(now))
        XCTAssertFalse(PhoneSetUp.isThisMachine(URL(string: "http://localhost.example.com")!))
    }
}

final class BackupSetupTests: XCTestCase {
    private final class Memory: TokenStore, @unchecked Sendable {
        var kept: [String: String] = [:]
        func save(key: String, value: String) { kept[key] = value }
        func read(key: String) throws -> String {
            guard let value = kept[key] else { throw KeychainError.itemNotFound }
            return value
        }
        func delete(key: String) { kept[key] = nil }
    }

    func testWhatWasChosenIsKeptButNotWhyOneFailed() throws {
        let store = Memory()
        var setup = BackupSetup(server: URL(string: "https://studio:6465")!, key: "k", phoneId: "pho_1")
        setup.kinds.livePhotos = false
        setup.queue.press(.pause, on: "a")
        setup.queue.skip("b")
        setup.queue.fail("c", "No.")
        try setup.save(to: store)
        let back = try XCTUnwrap(BackupSetup.load(from: store))
        XCTAssertEqual(back.kinds, setup.kinds)
        XCTAssertEqual(back.queue.paused, ["a"])
        XCTAssertEqual(back.queue.skipped, ["b"])
        XCTAssertTrue(back.queue.failed.isEmpty)
        try BackupSetup.remove(from: store)
        XCTAssertNil(BackupSetup.load(from: store))
    }

    func testHowManyAtOnceIsThreeUntilSomeoneChooses() throws {
        let store = Memory()
        var setup = BackupSetup(server: URL(string: "https://studio:6465")!, key: "k", phoneId: "pho_1")
        try setup.save(to: store)
        XCTAssertFalse(try XCTUnwrap(store.kept.values.first).contains("AtOnce"), "a phone set up before this still is")
        XCTAssertEqual(BackupSetup.load(from: store)?.atOnce, 3)
        setup.atOnce = 6
        try setup.save(to: store)
        XCTAssertEqual(BackupSetup.load(from: store)?.atOnce, 6)
        setup.atOnce = 99
        XCTAssertEqual(setup.atOnce, 10)
        setup.atOnce = 0
        XCTAssertEqual(setup.atOnce, 1)
        XCTAssertEqual(setup.videosWhenClosed, 2)
        setup.videosWhenClosed = 99
        XCTAssertEqual(setup.videosWhenClosed, 10)
    }
}

/// Asked before anyone types a password: whether backup can work with this server.
final class HandOverTests: XCTestCase {
    private let about = HandOverNotes.About(phoneId: "pho_1", libraryId: "lib_1", kinds: BackupKinds())
    private let now = Date(timeIntervalSince1970: 1_800_000_000)

    private func item(_ id: String, changed: Double = 0) -> BackupItem {
        BackupItem(id: id, kind: .photo, isVideo: false, takenAt: nil, bytes: 0,
                   changedAt: Date(timeIntervalSince1970: changed))
    }

    private func again(_ notes: HandOverNotes, about: HandOverNotes.About? = nil, now: Date? = nil) throws -> HandOverNotes {
        HandOverNotes(about: about ?? self.about, kept: try notes.data(), now: now ?? self.now)
    }

    func testASafePhotoIsLookedAtAgainOnlyOnceItChanged() throws {
        var notes = HandOverNotes(about: about)
        XCTAssertTrue(notes.isDue(item("a"), now: now))
        notes.isSafe(item("a"))
        let kept = try again(notes)
        XCTAssertFalse(kept.isDue(item("a"), now: now))
        XCTAssertTrue(kept.isDue(item("a", changed: 5), now: now))
    }

    func testNotesOfAnotherLibraryPhoneOrChoiceOfKindsSayNothing() throws {
        var notes = HandOverNotes(about: about)
        notes.isSafe(item("a"))
        for other in [HandOverNotes.About(phoneId: "pho_2", libraryId: "lib_1", kinds: BackupKinds()),
                      .init(phoneId: "pho_1", libraryId: "lib_2", kinds: BackupKinds()),
                      .init(phoneId: "pho_1", libraryId: "lib_1", kinds: BackupKinds(livePhotos: false))] {
            XCTAssertTrue(try again(notes, about: other).isDue(item("a"), now: now))
        }
        XCTAssertEqual(HandOverNotes(about: about, kept: Data("?".utf8)), HandOverNotes(about: about))
    }

    func testOneThatFailsWaitsLongerEachTimeAndHoldsUpNoOther() {
        var notes = HandOverNotes(about: about), at = now
        for minutes in [15.0, 60, 240, 960, 1440, 1440] {
            notes.failed("a", now: at)
            XCTAssertTrue(notes.isDue(item("b"), now: at))
            XCTAssertFalse(notes.isDue(item("a"), now: at + minutes * 60 - 1))
            at += minutes * 60
            XCTAssertTrue(notes.isDue(item("a"), now: at))
        }
        notes.isSafe(item("a"))
        notes.failed("a", now: at)
        XCTAssertTrue(notes.isDue(item("a", changed: 1), now: at + 15 * 60), "safe in between: it starts over")
    }

    func testWhenNobodyAnsweredTheWaitDoesntGrow() {
        var notes = HandOverNotes(about: about)
        for turn in 0..<5 {
            let at = now + Double(turn) * 300
            XCTAssertTrue(notes.isDue(item("a"), now: at))
            notes.missed("a", now: at)
            XCTAssertFalse(notes.isDue(item("a"), now: at + 299))
        }
    }

    func testAFileThatEndedTheTurnWhileItWasReadWaitsToo() throws {
        var notes = HandOverNotes(about: about)
        notes.willRead("a")
        let next = try again(notes)
        XCTAssertFalse(next.isDue(item("a"), now: now))
        XCTAssertTrue(try again(next, now: now + 20 * 60).isDue(item("a"), now: now + 20 * 60))
    }

    func testAFileIsReadOnceUntilItChanges() throws {
        var notes = HandOverNotes(about: about)
        notes.willRead("a")
        XCTAssertEqual(notes.didRead(.photo, of: item("a"), sha: "ab", size: 4).size, 4)
        let next = try again(notes)
        XCTAssertTrue(next.isDue(item("a"), now: now))
        XCTAssertEqual(next.hash(of: .photo, item("a"))?.sha, "ab")
        XCTAssertNil(next.hash(of: .liveVideo, item("a")))
        XCTAssertNil(next.hash(of: .photo, item("a", changed: 5)))
    }

    func testIOSIsGivenTheFilesOwnAddress() throws {
        let file = try JSONDecoder().decode(SentFile.self, from: Data(#"""
            {"file_id": "pfl_1", "photo": "a", "file": "photo", "size": 4, "received": 0, "state": "sending", "safe": false}
            """#.utf8))
        let client = PhoneBackupClient(server: URL(string: "https://macstudio.local:6465")!, key: "k", session: .shared)
        let request = try XCTUnwrap(client.upload(of: file, .onPort(6466)))
        XCTAssertEqual(request.url?.absoluteString, "https://macstudio.local:6466/v1/phone-backup/files/pfl_1")
        XCTAssertEqual(request.httpMethod, "PUT")
        XCTAssertEqual(request.value(forHTTPHeaderField: "Authorization"), "Bearer k")
        for (server, at) in [("https://photos.example.test", "https://photos.example.test"),
                             ("https://box.tail1234.ts.net:8443", "https://box.tail1234.ts.net:8443")] {
            let client = PhoneBackupClient(server: URL(string: server)!, key: "k", session: .shared)
            XCTAssertEqual(client.upload(of: file, .upTo(1))?.url?.absoluteString, "\(at)/v1/phone-backup/files/pfl_1")
        }
    }

    func testAServerSaysWhereIOSCanSend() throws {
        func closed(_ more: String) throws -> SendsClosed? {
            try JSONDecoder().decode(PhoneBackupHere.self, from: Data(
                #"{"phone_id": "pho_1", "name": "Ada's iPhone", "on": true\#(more)}"#.utf8)).closed
        }
        XCTAssertEqual(try closed(#", "background_port": 6466, "background_limit": 100"#), .onPort(6466))
        XCTAssertEqual(try closed(#", "background_port": null, "background_limit": 100"#), .upTo(100))
        XCTAssertNil(try closed(#", "background_port": null, "background_limit": null"#))
        XCTAssertNil(try closed(""))
    }

    func testAnOlderServerHasNoPortForIt() throws {
        let here = try JSONDecoder().decode(PhoneBackupHere.self, from: Data(
            #"{"phone_id": "pho_1", "name": "Ada's iPhone", "on": true, "library_name": "iPhone"}"#.utf8))
        XCTAssertNil(here.backgroundPort)
        XCTAssertNil(here.libraryId)
    }

    private final class Store: TokenStore, @unchecked Sendable {
        var items: [String: String] = [:]
        var error: KeychainError?
        func save(key: String, value: String) { items[key] = value }
        func read(key: String) throws -> String {
            if let error { throw error }
            guard let value = items[key] else { throw KeychainError.itemNotFound }
            return value
        }
        func delete(key: String) { items[key] = nil }
    }

    func testALockedKeychainIsntTakenForNoBackup() throws {
        let store = Store()
        XCTAssertNil(try BackupSetup.read(from: store))
        let setup = BackupSetup(server: URL(string: "https://macstudio:6465")!, key: "k", phoneId: "pho_1")
        try setup.save(to: store)
        XCTAssertEqual(try BackupSetup.read(from: store), setup)
        store.error = .unexpectedStatus(-25308)
        XCTAssertThrowsError(try BackupSetup.read(from: store))
    }

    func testAnAppThatWasSwipedAwayIsntOpenForLong() {
        let store = Store()
        XCTAssertFalse(AppIsOpen.isSaid(in: store, now: now))
        AppIsOpen.say(to: store, now: now)
        XCTAssertTrue(AppIsOpen.isSaid(in: store, now: now + 60), "said again a little late")
        XCTAssertFalse(AppIsOpen.isSaid(in: store, now: now + 90))
        AppIsOpen.over(in: store)
        XCTAssertFalse(AppIsOpen.isSaid(in: store, now: now))
    }
}

final class PhoneSetUpCheckTests: XCTestCase {
    override func tearDown() {
        MockURLProtocol.requestHandler = nil
        MockURLProtocol.answersForServer = true
        super.tearDown()
    }

    /// Why a phone can't be set up with a server that answers so; nil when it can.
    private func problem(at address: String = "https://lumiverb.test", api: Int = AddedIn.phoneBackup,
                         settings: String = #"{"library_id": "lib_1", "keep_days": 30}"#,
                         network: String = "{}") async throws -> PhoneSetUp.Problem? {
        MockURLProtocol.answersForServer = false
        MockURLProtocol.requestHandler = { @Sendable request in
            let body = switch request.url!.path {
            case "/v1/server": #"{"api": \#(api), "oldest_api": 1}"#
            case "/v1/phone-backup/settings": settings
            default: network
            }
            return (HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil,
                                    headerFields: ["Content-Type": "application/json"])!, Data(body.utf8))
        }
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [MockURLProtocol.self]
        let client = APIClient(baseURL: URL(string: address)!, session: URLSession(configuration: config), accessToken: "jwt")
        do {
            try await PhoneSetUp.check(client)
            return nil
        } catch let problem as PhoneSetUp.Problem {
            return problem
        }
    }

    func testAServerWithALibraryForPhonesIsReady() async throws {
        let found = try await problem()
        XCTAssertNil(found)
    }

    func testAnOlderServerIsNotAskedForWhatItLacks() async throws {
        let found = try await problem(api: AddedIn.phoneBackup - 1, settings: "not JSON")
        XCTAssertEqual(found, .serverTooOld)
    }

    func testBackupThatIsOffIsSaidSo() async throws {
        let found = try await problem(settings: #"{"library_id": null, "keep_days": 30}"#)
        XCTAssertEqual(found, .off)
    }

    func testTheServersOwnReasonIsPassedOn() async throws {
        let found = try await problem(settings: #"{"library_id": "lib_1", "keep_days": 30, "problem": "The drive is full."}"#)
        XCTAssertEqual(found, .server("The drive is full."))
    }

    func testAServerWithoutHTTPSIsNotReady() async throws {
        let found = try await problem(at: "http://studio.test:6464", network: #"{"https_addresses": []}"#)
        XCTAssertEqual(found, .needsHTTPS)
    }

    func testItsSettingsPageIsOnTheServerItself() {
        XCTAssertEqual(ErrorLink.phoneBackupSettings(on: URL(string: "http://studio.test:6464")!).url.absoluteString,
                       "http://studio.test:6464/settings/phone-backup")
    }
}

final class BackupStandingTests: XCTestCase {
    private func file(_ part: String, _ state: String, has: Int = 10, safe: Bool) throws -> SentFile {
        try JSONDecoder().decode(SentFile.self, from: Data("""
        {"file_id": "pfl_1", "photo": "p1", "file": "\(part)", "size": 10, "received": \(has), "state": "\(state)",
         "sha": null, "safe": \(safe)}
        """.utf8))
    }

    func testAPhotoIsSafeOnceEachOfItsFilesIs() throws {
        let photo = try file("photo", "kept", safe: true)
        let moving = try file("live_video", "kept", safe: true)
        XCTAssertEqual(BackupStanding([.photo, .liveVideo], [photo, moving]), .safe)
        XCTAssertEqual(BackupStanding([.photo, .liveVideo], [photo, try file("live_video", "checking", safe: false)]), .checking)
        XCTAssertEqual(BackupStanding([.photo, .liveVideo], [photo, try file("live_video", "sending", has: 0, safe: false)]), .begun(0.5))
        // A file that was never begun.
        XCTAssertEqual(BackupStanding([.photo, .liveVideo], [photo]), .begun(0.99))
    }

    func testTheListOfEditsIsntWaitedFor() throws {
        XCTAssertEqual(BackupStanding([.photo, .adjustments], [try file("photo", "kept", safe: true)]), .safe)
    }

    func testOneWithNoOriginalIsNeverSafe() throws {
        XCTAssertEqual(BackupStanding([], []), .begun(0))
        XCTAssertNotEqual(BackupStanding([.adjustments], [try file("adjustments", "kept", safe: true)]), .safe)
    }
}
