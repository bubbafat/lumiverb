import XCTest
@testable import LumiverbKit

/// A turn of giving iOS files to send, against a made-up phone, server and iOS.
final class HandOverTurnTests: XCTestCase, @unchecked Sendable {
    private final class World: OriginalFiles, UploadsByIOS, @unchecked Sendable {
        struct Unreadable: Error {}

        // The phone: what each photo has, and what's read of it.
        var photos: [String: [BackupPart]] = [:]
        var inICloud: Set<String> = []
        var saysSizes = true
        var read: [String] = []
        var onRead: (@Sendable () async throws -> Void)?
        // The server.
        var on = true, port: Int? = 6466, isReached = true
        var upTo: Int? // in MB, to its ordinary address
        var has: [String: String] = [:] // "photo/part": its state
        var sizes: [String: Int] = [:], received: [String: Int] = [:] // the same, in MB
        var begun: [String] = [], asked: [[String]] = []
        var refuses: [String: (Int, String)] = [:]
        // iOS.
        var limit = 200
        var given: [String] = [], isCalledOff = false
        var wontTake: Set<String> = []
        var notes: Data?

        func files(of photo: String) -> [(part: BackupPart, name: String, file: String)]? {
            photos[photo]?.map { ($0, "\(photo).HEIC", "\(photo)/\($0.rawValue)") }
        }
        func isBeingMade(_ photo: String) -> Bool { photos[photo] == [] }
        func hash(_ file: String) async throws -> (sha: String, size: Int) {
            try await onRead?()
            read.append(file)
            if inICloud.contains(file) { throw Unreadable() }
            return (String(repeating: "a", count: 64), size(file))
        }

        func going() -> Set<String> { Set(given.map { $0 }) }
        func give(_ files: [(to: URLRequest, file: String)]) async throws {
            if files.contains(where: { wontTake.contains($0.file) }) { throw Unreadable() }
            for (to, file) in files {
                XCTAssertEqual(to.url?.absoluteString,
                               "https://mac.test:\(port ?? 6465)/v1/phone-backup/files/\(Self.id(file))")
                given.append(Self.id(file))
            }
        }
        func letGo() async throws -> EndedUploads { EndedUploads() }
        func callOff() async throws { isCalledOff = true }

        func size(of file: String) -> Int? { saysSizes ? size(file) : nil }
        func size(_ file: String) -> Int { sizes[file].map { $0 * 1_000_000 } ?? 4 }
        /// Every byte of these is there, and iOS is finished with them.
        func arrived(_ files: String...) {
            for file in files {
                has[file] = "kept"
                given.removeAll { $0 == Self.id(file) }
            }
        }

        static func id(_ file: String) -> String { "pfl_" + file.replacingOccurrences(of: "/", with: "_") }

        func answer(_ path: String, _ body: [String: Any]) -> (Int, Any) {
            func file(_ name: String, _ state: String) -> [String: Any] {
                let parts = name.split(separator: "/").map(String.init)
                return ["file_id": Self.id(name), "photo": parts[0], "file": parts[1], "size": size(name),
                        "received": (received[name] ?? 0) * 1_000_000, "state": state, "safe": state == "kept"]
            }
            switch path {
            case "/v1/phone-backup/me":
                var me: [String: Any] = ["phone_id": "pho_1", "name": "Ada's iPhone", "on": on, "library_id": "lib_1"]
                me["background_port"] = port
                me["background_limit"] = upTo.map { $0 * 1_000_000 }
                return (200, me)
            case "/v1/phone-backup/known":
                let photos = body["photos"] as! [String]
                asked.append(photos)
                return (200, ["files": has.filter { photos.contains(String($0.key.split(separator: "/")[0])) }.map(file)])
            default:
                let name = "\(body["photo"]!)/\(body["file"]!)"
                if let (status, code) = refuses[name] { return (status, ["error": ["code": code, "message": "No."]]) }
                begun.append(name)
                has[name] = has[name] ?? "sending"
                return (200, file(name, has[name]!))
            }
        }
    }

    private let world = World()
    private let now = Date(timeIntervalSince1970: 1_800_000_000)
    private var setup = BackupSetup(server: URL(string: "https://mac.test:6465")!, key: "k", phoneId: "pho_1")

    override func setUp() {
        super.setUp()
        MockURLProtocol.answersForServer = false
        MockURLProtocol.requestHandler = { @Sendable [world] request in
            let body = (request.httpBody ?? request.httpBodyStream.map(Self.all)).flatMap {
                try? JSONSerialization.jsonObject(with: $0) as? [String: Any]
            }
            if request.httpMethod == "OPTIONS" {
                XCTAssertEqual(request.url?.absoluteString, "https://mac.test:6466/v1/phone-backup/files/")
                XCTAssertNil(request.value(forHTTPHeaderField: "Authorization"))
                guard world.isReached else { throw URLError(.cannotConnectToHost) }
            }
            let (status, said) = request.httpMethod == "OPTIONS" ? (200, [:]) : world.answer(request.url!.path, body ?? [:])
            return (HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil,
                                    headerFields: ["Content-Type": "application/json"])!,
                    try JSONSerialization.data(withJSONObject: said))
        }
    }

    override func tearDown() {
        MockURLProtocol.requestHandler = nil
        MockURLProtocol.answersForServer = true
        super.tearDown()
    }

    private static func all(_ stream: InputStream) -> Data {
        stream.open()
        defer { stream.close() }
        var data = Data(), some = [UInt8](repeating: 0, count: 65536)
        while case let n = stream.read(&some, maxLength: some.count), n > 0 { data.append(contentsOf: some[..<n]) }
        return data
    }

    /// The one after it was taken a minute earlier.
    private func item(_ id: String, _ place: Int) -> BackupItem {
        let isVideo = world.photos[id] == [.video]
        return BackupItem(id: id, kind: isVideo ? .video : .photo, isVideo: isVideo, takenAt: now - Double(place) * 60,
                          bytes: isVideo ? world.size("\(id)/video") : 0, changedAt: now)
    }

    @discardableResult
    private func turn(_ ids: [String], after over: EndedUploads = EndedUploads(), for time: Duration = .seconds(60),
                      later: TimeInterval = 0) async throws -> HandOverTurn<World, World>.Result {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [MockURLProtocol.self]
        let client = PhoneBackupClient(server: setup.server, key: setup.key, session: URLSession(configuration: config))
        let turn = HandOverTurn(setup: setup, client: client, originals: world, uploads: world) { [world] in
            world.notes = try? $0.data()
        }
        return try await turn.run(after: over, kept: world.notes, for: time, now: now + later) {
            ids.enumerated().map { item($1, $0) }
        }
    }

    func testEachIsBegunAtTheServerThenGivenToIOSInOrderAndOnlyOnce() async throws {
        world.photos = ["a": [.photo], "b": [.photo, .adjustments], "c": [.photo, .liveVideo]]
        let first = try await turn(["b", "a", "c"])
        XCTAssertEqual(world.begun, ["b/photo", "b/adjustments", "a/photo", "c/photo", "c/live_video"])
        XCTAssertEqual(world.given, world.begun.map(World.id))
        XCTAssertEqual(first, .init(hasMore: true, given: 5))
        let second = try await turn(["b", "a", "c"])
        XCTAssertEqual(second, .init(hasMore: true, given: 0), "on their way")
        XCTAssertEqual(world.begun.count, 5)
    }

    func testWhatsSafeIsAskedOnceAndThenLeftAlone() async throws {
        world.photos = ["a": [.photo], "b": [.photo]]
        world.has = ["a/photo": "kept", "b/photo": "checking"]
        let first = try await turn(["a", "b"])
        XCTAssertEqual(first, .init())
        try await turn(["a", "b"])
        XCTAssertEqual(world.asked, [["a", "b"], ["b"]])
        XCTAssertEqual(world.read, [])
    }

    func testAFileOnlyInICloudHoldsUpNoOtherAndIsntTriedAgainAtOnce() async throws {
        world.photos = ["a": [.photo], "b": [.photo]]
        world.inICloud = ["a/photo"]
        try await turn(["a", "b"])
        XCTAssertEqual(world.given, ["pfl_b_photo"])
        try await turn(["a", "b"], later: 14 * 60)
        XCTAssertEqual(world.read, ["a/photo", "b/photo"])
        try await turn(["a", "b"], later: 15 * 60)
        XCTAssertEqual(world.read, ["a/photo", "b/photo", "a/photo"])
    }

    func testOneTheServerWontTakeHoldsUpNoOther() async throws {
        world.photos = ["a": [.photo], "b": [.photo]]
        world.refuses = ["a/photo": (409, "phone_file_keeps_changing")]
        try await turn(["a", "b"])
        XCTAssertEqual(world.given, ["pfl_b_photo"])
    }

    func testADriveThatsAwayEndsTheTurnAndNothingIsReadTwice() async throws {
        world.photos = ["a": [.photo], "b": [.photo]]
        world.refuses = ["a/photo": (503, "library_away")]
        do {
            try await turn(["a", "b"])
            XCTFail("the server said its drive is away")
        } catch let problem as BackupProblem {
            XCTAssertEqual(problem, .notNow("No."))
        }
        world.refuses = [:]
        try await turn(["a", "b"])
        XCTAssertEqual(world.read, ["a/photo", "b/photo"])
        XCTAssertEqual(world.given, ["pfl_a_photo", "pfl_b_photo"])
    }

    func testThereIsRoomForAllOfAPhotosFilesOrForNone() async throws {
        world.photos = ["a": [.photo, .liveVideo], "b": [.photo, .liveVideo]]
        world.limit = BackupPart.allCases.count + 1
        let result = try await turn(["a", "b"])
        XCTAssertEqual(world.given, ["pfl_a_photo", "pfl_a_live_video"])
        XCTAssertEqual(result, .init(hasMore: true, given: 2))
    }

    func testTimeUpIsntTheEnd() async throws {
        world.photos = ["a": [.photo]]
        let result = try await turn(["a"], for: .zero)
        XCTAssertEqual(result, .init(hasMore: true, given: 0))
        XCTAssertEqual(world.read, [])
    }

    func testAServerWithoutThePortOrWithBackupOffCallsItOff() async throws {
        world.photos = ["a": [.photo]]
        world.port = nil
        let noPort = try await turn(["a"])
        XCTAssertTrue(world.isCalledOff)
        (world.port, world.on, world.isCalledOff) = (6466, false, false)
        let off = try await turn(["a"])
        XCTAssertTrue(world.isCalledOff)
        XCTAssertEqual([noPort, off], [.init(), .init()])
        XCTAssertEqual(world.given, [])
    }

    // MARK: - To the server's ordinary address

    /// Without the phones' port, each file goes in one request: what's too big for that waits for the open app.
    func testToTheOrdinaryAddressGoesWhatFitsInOneRequest() async throws {
        (world.port, world.upTo, world.isReached) = (nil, 100, false) // it has answered: nothing is asked of a port
        world.photos = ["a": [.photo], "long": [.video], "raw": [.photo, .raw], "short": [.video]]
        world.sizes = ["long/video": 101, "raw/raw": 120, "short/video": 100]
        let ids = ["long", "raw", "a", "short"]
        let first = try await turn(ids)
        XCTAssertEqual(world.given, ["pfl_a_photo", "pfl_short_video"])
        XCTAssertEqual(world.begun, ["a/photo", "short/video"], "none of a photo's files without the others")
        XCTAssertEqual(world.read, ["a/photo", "short/video"], "a long one isn't read to find that out")
        XCTAssertEqual(first, .init(hasMore: true, given: 2))
        world.arrived("a/photo", "short/video")
        world.asked = []
        let second = try await turn(ids)
        XCTAssertEqual(second, .init(), "nothing to be woken for")
        XCTAssertEqual(Set(world.asked.flatMap { $0 }), ["a", "short"], "nor to look at again")
    }

    func testOneWhoseSizePhotosDoesntSayIsReadOnce() async throws {
        (world.port, world.upTo, world.saysSizes) = (nil, 100, false)
        world.photos = ["long": [.video]]
        world.sizes = ["long/video": 101]
        for _ in 1...2 {
            let result = try await turn(["long"])
            XCTAssertEqual(result, .init())
        }
        XCTAssertEqual(world.read, ["long/video"])
        XCTAssertEqual(world.begun, [])
    }

    func testOnceThereIsAPortTheBigOnesGoTooAndItsTheOneUsed() async throws {
        (world.port, world.upTo) = (nil, 100)
        world.photos = ["long": [.video]]
        world.sizes = ["long/video": 2000]
        try await turn(["long"])
        XCTAssertEqual(world.given, [])
        world.port = 6466
        try await turn(["long"])
        XCTAssertEqual(world.given, ["pfl_long_video"])
    }

    /// Each time it's sent from its beginning: on a connection that can't get it there, that would never end.
    func testAFileThatStartsOverIsTriedLessAndLessOften() async throws {
        func waits() async throws -> [Int] {
            (world.given, world.has, world.notes) = ([], [:], nil)
            var at = 0, all: [Int] = []
            try await turn(["a"])
            for _ in 1...6 {
                world.given = []
                try await turn(["a"], after: EndedUploads(missed: ["a"]), later: TimeInterval(at * 60))
                let from = at
                while world.given.isEmpty {
                    at += 5
                    try await turn(["a"], later: TimeInterval(at * 60))
                }
                all.append(at - from)
            }
            return all
        }
        world.photos = ["a": [.photo]]
        let onPort = try await waits()
        XCTAssertEqual(onPort, [5, 5, 5, 5, 5, 5], "it goes on from where it was")
        (world.port, world.upTo) = (nil, 100)
        let ordinary = try await waits()
        XCTAssertEqual(ordinary, [5, 5, 5, 15, 60, 240])
    }

    func testAPortThatCantBeReachedIsSaidAndNothingIsGivenToFail() async throws {
        world.photos = ["a": [.photo]]
        world.isReached = false
        do {
            try await turn(["a"])
            XCTFail("iOS couldn't have sent it")
        } catch let problem as BackupProblem {
            XCTAssertEqual(problem, .notNow("Port 6466 on your server can't be reached."))
        }
        XCTAssertEqual(world.given, [])
        world.isReached = true
        try await turn(["a"])
        XCTAssertEqual(world.given, ["pfl_a_photo"])
    }

    /// Or nobody would wake it: iOS calls by itself only when there's something new in Photos.
    func testWhatWaitsAnHourAtMostIsWorthBeingWokenFor() async throws {
        world.photos = ["a": [.photo]]
        world.inICloud = ["a/photo"]
        var hours = 0.0, woken: [Bool] = []
        for wait in [0, 0.25, 1, 4] { // failed again each time it was due
            hours += wait
            let result = try await turn(["a"], later: hours * 3600)
            woken.append(result.hasMore)
        }
        XCTAssertEqual(woken, [true, true, false, false])
        XCTAssertEqual(world.read.count, 4)
        let missed = try await turn(["b"], after: EndedUploads(missed: ["b"]))
        XCTAssertTrue(missed.hasMore)
    }

    func testADriveThatWasAwaySaysNothingOfTheFile() {
        var ended = EndedUploads()
        ended.failed("away", answer: ["content-type": "application/json", "retry-after": "300"])
        ended.failed("nobody", answer: nil)
        ended.failed("restarting", answer: ["content-type": "text/html"])
        ended.failed("no", answer: ["content-type": "application/json"])
        XCTAssertEqual(ended, EndedUploads(refused: ["no"], missed: ["away", "nobody", "restarting"]))
    }

    func testOneIOSWontTakeHoldsUpNoOther() async throws {
        world.photos = ["a": [.photo], "b": [.photo]]
        world.wontTake = ["a/photo"]
        try await turn(["a", "b"])
        XCTAssertEqual(world.given, ["pfl_b_photo"])
    }

    func testWhenIOSTakesNothingTheRestArentTriedOneByOne() async throws {
        let ids = ["a", "b", "c", "d", "e"]
        world.photos = Dictionary(uniqueKeysWithValues: ids.map { ($0, [BackupPart.photo]) })
        world.wontTake = Set(ids.map { "\($0)/photo" })
        do {
            try await turn(ids)
            XCTFail("iOS took nothing")
        } catch is World.Unreadable {}
        XCTAssertEqual(world.read, ["a/photo", "b/photo", "c/photo"])
    }

    func testNothingIsKeptOfADeletedPhoto() async throws {
        world.photos = ["a": [.photo], "b": [.photo]]
        world.has = ["a/photo": "kept", "b/photo": "kept"]
        try await turn(["a", "b"])
        try await turn(["b"])
        XCTAssertFalse(String(decoding: world.notes!, as: UTF8.self).contains(#""a""#))
        try await turn(["a", "b"])
        XCTAssertEqual(world.asked, [["a", "b"], ["a"]], "b was remembered")
    }

    func testAPhotoIOSIsStillMakingIsntInTrouble() async throws {
        world.photos = ["a": []]
        try await turn(["a"])
        world.photos = ["a": [.photo]]
        try await turn(["a"])
        XCTAssertEqual(world.given, ["pfl_a_photo"])
    }

    func testWhatIOSCouldntSendIsGivenAgainLater() async throws {
        world.photos = ["a": [.photo], "b": [.photo]]
        try await turn(["a", "b"])
        world.given = []
        let over = EndedUploads(refused: ["a"], missed: ["b"])
        try await turn(["a", "b"], after: over, later: 60)
        XCTAssertEqual(world.given, [])
        try await turn(["a", "b"], later: 60 + 5 * 60)
        XCTAssertEqual(world.given, ["pfl_b_photo"])
        try await turn(["a", "b"], later: 60 + 15 * 60)
        XCTAssertEqual(world.given, ["pfl_b_photo", "pfl_a_photo"])
        XCTAssertEqual(world.read, ["a/photo", "b/photo", "a/photo"], "only the one the server said no to is read again")
    }

    func testALongVideoIOSWontWaitForEndsOnlyOneTurn() async throws {
        world.photos = ["long": [.video], "a": [.photo]]
        let about = HandOverNotes.About(phoneId: "pho_1", libraryId: "lib_1", kinds: BackupKinds())
        var notes = HandOverNotes(about: about)
        notes.willRead("long") // what's kept when iOS ends the app there
        world.notes = try notes.data()
        try await turn(["long", "a"])
        XCTAssertEqual(world.given, ["pfl_a_photo"])
    }

    func testALeftTurnKeepsWhatItWasReadingAsTrouble() async throws {
        world.photos = ["a": [.photo], "b": [.photo]]
        world.onRead = { withUnsafeCurrentTask { $0?.cancel() }; throw CancellationError() }
        let left = await Task { try await turn(["a", "b"]) }.result // cancelled from inside, and only it
        XCTAssertThrowsError(try left.get()) { XCTAssertTrue($0 is CancellationError) }
        world.onRead = nil
        try await turn(["a", "b"])
        XCTAssertEqual(world.given, ["pfl_b_photo"])
    }

    private func videos(_ sizes: [String: Int], received: [String: Int] = [:]) {
        world.photos = sizes.mapValues { _ in [.video] }
        world.sizes = Dictionary(uniqueKeysWithValues: sizes.map { ("\($0)/video", $1) })
        world.received = Dictionary(uniqueKeysWithValues: received.map { ("\($0)/video", $1) })
        for id in received.keys { world.has["\(id)/video"] = "sending" }
    }

    /// Given all of them, iOS sends a little of each in turn, and none is whole for hours.
    func testOfLongVideosIOSGetsAFewAtATimeThoseNearestTheirEndFirst() async throws {
        videos(["a": 1200, "b": 2800, "c": 1800, "d": 1400, "e": 4000], received: ["b": 2600, "c": 800])
        let ids = ["a", "b", "c", "d", "e"]
        let first = try await turn(ids)
        XCTAssertEqual(world.given, ["pfl_b_video", "pfl_c_video", "pfl_a_video"], "the first two are short of 2 GB")
        XCTAssertEqual(first, .init(hasMore: true, given: 3))
        XCTAssertEqual(world.read, ["b/video", "c/video", "a/video"], "no others are read for nothing")
        let second = try await turn(ids)
        XCTAssertEqual(second, .init(hasMore: true, given: 0), "it has enough")
        world.arrived("b/video")
        try await turn(ids)
        XCTAssertEqual(world.given, ["pfl_c_video", "pfl_a_video"], "2.2 GB of two")
        world.arrived("c/video")
        try await turn(ids)
        XCTAssertEqual(world.given, ["pfl_a_video", "pfl_d_video"])
        world.arrived("a/video", "d/video")
        let last = try await turn(ids)
        XCTAssertEqual(world.given, ["pfl_e_video"])
        XCTAssertEqual(last, .init(hasMore: true, given: 1))
        world.arrived("e/video")
        let over = try await turn(ids)
        XCTAssertEqual(over, .init())
    }

    func testShortVideosGoInLargerGroups() async throws {
        let ids = (10..<40).map { "v\($0)" }
        videos(Dictionary(uniqueKeysWithValues: ids.map { ($0, 100) }))
        try await turn(ids)
        XCTAssertEqual(world.given.count, 20)
    }

    func testSomeoneCanGiveIOSMoreVideosAtATime() async throws {
        let ids = (10..<20).map { "v\($0)" }
        videos(Dictionary(uniqueKeysWithValues: ids.map { ($0, 3000) }))
        try await turn(ids)
        XCTAssertEqual(world.given.count, 2)
        setup.videosWhenClosed = 5
        try await turn(ids)
        XCTAssertEqual(world.given.count, 5)
    }

    func testVideosPressedToGoFirstHoldUpNoPhoto() async throws {
        videos(["a": 2000, "b": 2000, "c": 2000])
        world.photos["p"] = [.photo]
        for id in ["c", "b", "a"] { setup.queue.press(.sendNext, on: id) }
        try await turn(["p", "a", "b", "c"])
        XCTAssertEqual(world.given, ["pfl_c_video", "pfl_b_video", "pfl_p_photo"])
    }

    func testAFirstBackupIsAskedAboutFiveHundredAtATime() async throws {
        let ids = (0..<1200).map { "p\($0)" }
        world.photos = Dictionary(uniqueKeysWithValues: ids.map { ($0, [BackupPart.photo]) })
        world.has = Dictionary(uniqueKeysWithValues: ids.dropLast().map { ("\($0)/photo", "kept") })
        let result = try await turn(ids)
        XCTAssertEqual(world.asked.map(\.count), [500, 500, 200])
        XCTAssertEqual(result, .init(hasMore: true, given: 1))
    }
}
