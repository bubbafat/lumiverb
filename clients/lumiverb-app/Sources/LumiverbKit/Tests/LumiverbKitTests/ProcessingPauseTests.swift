import XCTest
import Foundation
@testable import LumiverbKit

/// Pausing the server's processing from the Mac's menu bar: the calls, the status line for each
/// state, and who's offered it.
final class ProcessingPauseTests: XCTestCase {
    private let base = URL(string: "https://media.local:8443")!
    private var calendar: Calendar = {
        var c = Calendar(identifier: .gregorian)
        c.timeZone = TimeZone(identifier: "America/Los_Angeles")!
        return c
    }()
    private let locale = Locale(identifier: "en_US")

    private func at(_ text: String) -> Date {
        let f = ISO8601DateFormatter()
        return f.date(from: text)!
    }

    private func decoder() -> JSONDecoder {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }

    override func tearDown() {
        MockURLProtocol.requestHandler = nil
        super.tearDown()
    }

    private func client() -> APIClient {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [MockURLProtocol.self]
        return APIClient(baseURL: base, session: URLSession(configuration: config), accessToken: "t")
    }

    /// Times as the formatter says them, with the narrow space some systems put before AM and PM
    /// made a plain one.
    private func plain(_ text: String) -> String {
        text.replacingOccurrences(of: "\u{202F}", with: " ")
    }

    // MARK: - The calls

    func testPausingSaysHowLongAsOneNumberAndResumingSaysNone() async throws {
        let sent = SentRequests()
        MockURLProtocol.requestHandler = { request in
            sent.add(request.httpMethod ?? "", request.url!.path, sentBody(request))
            return (HTTPURLResponse(url: request.url!, statusCode: 204, httpVersion: nil, headerFields: nil)!, Data())
        }
        let api = client()
        try await api.pauseProcessing(minutes: 120)
        try await api.pauseProcessing(minutes: ProcessingPause.forever)
        try await api.resumeProcessing()

        let calls = sent.all
        XCTAssertEqual(calls.map(\.method), ["POST", "POST", "POST"])
        XCTAssertEqual(calls.map(\.path), ["/v1/producers/all/pause", "/v1/producers/all/pause", "/v1/producers/all/resume"])
        XCTAssertEqual(calls[0].body["scope"] as? String, "work")
        XCTAssertEqual(calls[0].body["minutes"] as? Int, 120)
        XCTAssertEqual(calls[1].body["minutes"] as? Int, 2_147_483_647)
        XCTAssertEqual(calls[2].body["scope"] as? String, "work")
        XCTAssertNil(calls[2].body["minutes"], "resuming takes no minutes")
    }
}

/// A request's JSON body (URLSession may move it onto a stream before the mock sees it).
private func sentBody(_ request: URLRequest) -> [String: Any] {
        var data = request.httpBody ?? Data()
        if data.isEmpty, let stream = request.httpBodyStream {
            stream.open()
            defer { stream.close() }
            var buffer = [UInt8](repeating: 0, count: 4096)
            while stream.hasBytesAvailable {
                let n = stream.read(&buffer, maxLength: buffer.count)
                if n <= 0 { break }
                data.append(buffer, count: n)
            }
        }
        return (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
    }

extension ProcessingPauseTests {
    func testARefusedPauseSaysWhyTheServerGave() async {
        MockURLProtocol.requestHandler = { request in
            let json = #"{"error": {"code": "admin_required", "message": "Admins only."}}"#
            return (HTTPURLResponse(url: request.url!, statusCode: 403, httpVersion: nil, headerFields: nil)!,
                    Data(json.utf8))
        }
        do {
            try await client().pauseProcessing(minutes: 60)
            XCTFail("a refused pause throws")
        } catch {
            XCTAssertEqual(error as? APIError, .serverError(statusCode: 403, message: "Admins only."))
        }
    }

    func testTheQueueIsReadAsTheServerSaysIt() async throws {
        MockURLProtocol.requestHandler = { request in
            XCTAssertEqual(request.url!.path, "/v1/producers/queue")
            let json = """
            {"live": true, "at": "2026-12-21T18:00:00Z", "state": "paused", "paused_all": true, "ends_in": 7200,
             "running": {"lumiverb.video.analysis_proxy": 1, "lumiverb.image.description": 2}, "waiting": {},
             "switches": [{"target": "upkeep", "title": "Upkeep", "paused": true, "paused_by": null,
                           "paused_at": "2026-12-21T17:00:00Z", "ends_in": 2147483647, "waits": []}],
             "libraries": [{"library_id": "lib_1", "name": "Beach", "reader": "server", "paused": true,
                            "ends_in": 7200, "waits": []}], "eta": null}
            """
            return (HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: nil)!,
                    Data(json.utf8))
        }
        let status = try await client().processingStatus()
        XCTAssertEqual(status, ProcessingStatus(
            live: true, state: "paused", pausedAll: true, endsIn: 7200,
            running: status.running,  // its kinds' names, as the decoder rewrites them: only the count is used
            switches: [.init(target: "upkeep", title: "Upkeep", paused: true, endsIn: ProcessingPause.forever)],
            libraries: [.init(libraryId: "lib_1", name: "Beach", paused: true, endsIn: 7200)],
            pauseGroups: false))  // a server from before the group pauses
        XCTAssertEqual(status.running.values.sorted(), [1, 2])
        XCTAssertEqual(status.finishing, 3)
        XCTAssertTrue(status.timedPauses)
    }

    func testAServerFromBeforeTimedPausesReadsAsPausedUntilResumed() throws {
        let json = #"{"live": false, "state": "paused", "switches": [{"target": "upkeep", "title": "Upkeep", "paused": true}]}"#
        let status = try decoder().decode(ProcessingStatus.self, from: Data(json.utf8))
        XCTAssertFalse(status.pausedAll)
        XCTAssertEqual(status.endsIn, 0)
        XCTAssertEqual(status.switches.first?.endsIn, ProcessingPause.forever)
        XCTAssertEqual(status.line(readAt: Date()), "Paused")
        // It would ignore minutes and pause until someone resumes, so the menu offers only that.
        XCTAssertFalse(status.timedPauses)
    }

    // MARK: - The status line

    func testTheStatusLineForEachState() {
        let now = at("2026-12-22T02:00:00Z")  // 6:00 pm in Los Angeles
        func line(_ s: ProcessingStatus, readAt: Date? = nil) -> String {
            plain(s.line(readAt: readAt ?? now, now: now, calendar: calendar, locale: locale))
        }
        XCTAssertEqual(line(.init(live: true, state: "running", pausedAll: false, endsIn: 0,
                                  running: ["scan": 1])), "Running")
        XCTAssertEqual(line(.init(live: true, state: "partly", pausedAll: false, endsIn: 0)), "Partly paused")
        XCTAssertEqual(line(.init(live: true, state: "paused", pausedAll: true, endsIn: ProcessingPause.forever)),
                       "Paused")
        // Ends by itself: by this Mac's clock, in its own time zone.
        XCTAssertEqual(line(.init(live: true, state: "paused", pausedAll: true, endsIn: 7200 + 40 * 60)),
                       "Paused until 8:40 PM")
        // Counted from when it was read, not from now.
        XCTAssertEqual(line(.init(live: true, state: "paused", pausedAll: true, endsIn: 3600),
                            readAt: now.addingTimeInterval(-600)), "Paused until 6:50 PM")
        // What's running finishes.
        XCTAssertEqual(line(.init(live: true, state: "paused", pausedAll: true, endsIn: 7200,
                                  running: ["a": 1, "b": 1])), "Pausing until 8:00 PM, 2 jobs finishing")
        XCTAssertEqual(line(.init(live: true, state: "paused", pausedAll: true, endsIn: ProcessingPause.forever,
                                  running: ["a": 1])), "Pausing, 1 job finishing")
        // A scheduler that isn't running has nothing finishing.
        XCTAssertEqual(line(.init(live: false, state: "paused", pausedAll: true, endsIn: ProcessingPause.forever,
                                  running: ["a": 1])), "Paused")
        // Paused switch by switch, not by Pause all: no end to say.
        XCTAssertEqual(line(.init(live: true, state: "paused", pausedAll: false, endsIn: 0)), "Paused")
    }

    func testAnEndAnotherDaySaysTheDay() {
        let now = at("2026-12-22T02:00:00Z")  // Mon Dec 21, 6:00 pm in Los Angeles
        func when(_ hours: Double) -> String {
            plain(ProcessingPause.when(now.addingTimeInterval(hours * 3600), now: now, calendar: calendar, locale: locale))
        }
        XCTAssertEqual(when(2), "8:00 PM")
        XCTAssertEqual(when(14), "Tue 8:00 AM")
        XCTAssertEqual(when(24 * 7), "Mon, Dec 28, 6:00 PM")
    }

    func testWhatStaysPausedWhenPauseAllEnds() {
        let status = ProcessingStatus(
            live: true, state: "paused", pausedAll: true, endsIn: 3600,
            switches: [.init(target: "upkeep", title: "Upkeep", paused: true, endsIn: ProcessingPause.forever),
                       .init(target: "lumiverb.image.text", title: "Text in photos", paused: true, endsIn: 3600),
                       .init(target: "lumiverb.image.faces", title: "Faces", paused: true, endsIn: 600)],
            libraries: [.init(libraryId: "lib_1", name: "Beach", paused: true, endsIn: 7200),
                        .init(libraryId: "lib_2", name: "Stills", paused: true, endsIn: 3600)])
        XCTAssertEqual(status.staysPaused, ["Upkeep", "Scans of Beach"])
        XCTAssertEqual(status.staysPausedLine, "Upkeep and Scans of Beach stay paused.")

        let one = ProcessingStatus(live: true, state: "paused", pausedAll: true, endsIn: 3600,
                                   switches: [status.switches[0]])
        XCTAssertEqual(one.staysPausedLine, "Upkeep stays paused.")
        // Until someone resumes it: nothing ends, so nothing is left behind.
        let forever = ProcessingStatus(live: true, state: "paused", pausedAll: true, endsIn: ProcessingPause.forever,
                                       switches: status.switches)
        XCTAssertNil(forever.staysPausedLine)
    }

    // MARK: - The menu

    func testOnlyAnAdminNotTryingTheDemoIsOffered() {
        XCTAssertTrue(ProcessingPause.canPause(CurrentUser(userId: "u", email: nil, role: "admin")))
        XCTAssertFalse(ProcessingPause.canPause(CurrentUser(userId: "u", email: nil, role: "admin", demo: true)))
        XCTAssertFalse(ProcessingPause.canPause(CurrentUser(userId: "u", email: nil, role: "editor")))
        XCTAssertFalse(ProcessingPause.canPause(CurrentUser(userId: "u", email: nil, role: "viewer", demo: true)))
        XCTAssertFalse(ProcessingPause.canPause(nil))
    }

    func testTheServersComputerIsNamedByItsHostOrThisMac() {
        XCTAssertEqual(ProcessingPause.computerName(serverURL: "http://media.local:8080"), "media.local")
        XCTAssertEqual(ProcessingPause.computerName(serverURL: "https://photos.example.com/"), "photos.example.com")
        XCTAssertEqual(ProcessingPause.computerName(serverURL: "http://localhost:8080"), "this Mac")
        XCTAssertEqual(ProcessingPause.computerName(serverURL: "http://127.0.0.1:8080"), "this Mac")
        XCTAssertEqual(ProcessingPause.computerName(serverURL: "http://[::1]:8080"), "this Mac")
        XCTAssertEqual(ProcessingPause.computerName(serverURL: ""), "the server")
    }

    func testThePauseChoices() {
        func choices(_ now: Date) -> [ProcessingPause.Choice] {
            ProcessingPause.choices(now: now, calendar: calendar, locale: locale).map {
                .init(label: plain($0.label), minutes: $0.minutes)
            }
        }
        let evening = at("2026-12-22T02:00:00Z")  // Mon 6:00 pm in Los Angeles
        XCTAssertEqual(choices(evening), [
            .init(label: "1 hour", minutes: 60), .init(label: "2 hours", minutes: 120),
            .init(label: "Until 8 AM tomorrow", minutes: 14 * 60),
            .init(label: "Until I resume", minutes: 2_147_483_647)])
        let early = at("2026-12-22T10:30:00Z")  // Tue 2:30 am: this morning's 8
        XCTAssertEqual(choices(early)[2],
                       .init(label: "Until 8 AM", minutes: 5 * 60 + 30))
        let odd = at("2026-12-22T15:59:30Z")  // 7:59:30 am: half a minute is still a minute
        XCTAssertEqual(choices(odd)[2],
                       .init(label: "Until 8 AM", minutes: 1))
        for choice in ProcessingPause.choices() {
            XCTAssertTrue((1...ProcessingPause.mostMinutes).contains(choice.minutes)
                          || choice.minutes == ProcessingPause.forever, choice.label)
        }
    }

    func testAChoiceClickedLaterMeansWhatItSaid() {
        // The menu opened at 7:55 am: "Until 8 AM" is 5 minutes. Clicked at 7:58 it's 2; clicked
        // at 8:01 it has passed, and is never taken as tomorrow's 8 AM (or as until I resume).
        let opened = at("2026-12-22T15:55:00Z")
        let made = ProcessingPause.choices(now: opened, calendar: calendar, locale: locale)
        let morning = made[2]
        XCTAssertEqual(plain(morning.label), "Until 8 AM")
        XCTAssertEqual(morning.minutes(at: opened), 5)
        XCTAssertEqual(morning.minutes(at: at("2026-12-22T15:58:00Z")), 2)
        XCTAssertNil(morning.minutes(at: at("2026-12-22T16:01:00Z")))
        // The others are the same whenever they're clicked.
        let later = at("2026-12-22T19:00:00Z")
        XCTAssertEqual(made[0].minutes(at: later), 60)
        XCTAssertEqual(made[1].minutes(at: later), 120)
        XCTAssertEqual(made[3].minutes(at: later), ProcessingPause.forever)
    }
}

/// The requests a test's mock server was sent, safe across threads.
private final class SentRequests: @unchecked Sendable {
    struct Sent { let method: String; let path: String; let body: [String: Any] }
    private let lock = NSLock()
    private var sent: [Sent] = []
    func add(_ method: String, _ path: String, _ body: [String: Any]) {
        lock.lock(); defer { lock.unlock() }
        sent.append(Sent(method: method, path: path, body: body))
    }
    var all: [Sent] { lock.lock(); defer { lock.unlock() }; return sent }
}

// MARK: - Pausing by kind of work (Robert, Dec 22: "Pause… ▸ All / Scanning / AI and video")

extension ProcessingPauseTests {
    func testPausingAKindOfWorkPostsToItsGroup() async throws {
        let sent = SentRequests()
        MockURLProtocol.requestHandler = { request in
            sent.add(request.httpMethod ?? "", request.url!.path, sentBody(request))
            return (HTTPURLResponse(url: request.url!, statusCode: 204, httpVersion: nil, headerFields: nil)!, Data())
        }
        let api = client()
        try await api.pauseProcessing(minutes: 120, target: .aiVideo)
        try await api.pauseProcessing(minutes: ProcessingPause.forever, target: .scans)
        try await api.pauseProcessing(minutes: 60, target: .all)
        let calls = sent.all
        XCTAssertEqual(calls.map(\.path),
                       ["/v1/producers/ai_video/pause", "/v1/producers/scans/pause", "/v1/producers/all/pause"])
        XCTAssertEqual(calls[0].body["scope"] as? String, "work")
        XCTAssertEqual(calls[0].body["minutes"] as? Int, 120)
        XCTAssertEqual(calls[1].body["minutes"] as? Int, 2_147_483_647)
    }

    func testTheGroupsAreReadAsTheServerSaysThem() async throws {
        MockURLProtocol.requestHandler = { request in
            let json = """
            {"live": true, "state": "partly", "paused_all": false, "ends_in": 0, "running": {},
             "groups": {"ai_video": 7200, "scans": 2147483647}, "gpu_here": true, "ai_video_running": 1,
             "switches": [{"target": "lumiverb.image.faces", "title": "Faces", "paused": true, "ends_in": 7200,
                           "held_by": "ai_video"},
                          {"target": "upkeep", "title": "Upkeep", "paused": false, "ends_in": 0, "held_by": null}],
             "libraries": [{"library_id": "lib_1", "name": "Beach", "paused": true, "ends_in": 2147483647,
                            "held_by": "scans"}]}
            """
            return (HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: nil)!,
                    Data(json.utf8))
        }
        let status = try await client().processingStatus()  // the app's decoder: it rewrites snake case keys
        XCTAssertEqual(status.groups, [.aiVideo: 7200, .scans: ProcessingPause.forever])
        XCTAssertTrue(status.pauseGroups)
        XCTAssertTrue(status.gpuHere)
        XCTAssertEqual(status.aiVideoRunning, 1)
        XCTAssertEqual(status.switches.map(\.heldBy), ["ai_video", nil])
        XCTAssertEqual(status.libraries.map(\.heldBy), ["scans"])
    }

    func testANullGroupsIsAServerWithoutThem() throws {
        let json = #"{"live": true, "state": "running", "paused_all": false, "ends_in": 0, "groups": null}"#
        let status = try JSONDecoder().decode(ProcessingStatus.self, from: Data(json.utf8))
        XCTAssertFalse(status.pauseGroups)
        XCTAssertEqual(status.groups, [:])
    }

    func testAGroupIsKnownByEitherSpellingOfItsKey() {
        XCTAssertEqual(ProcessingPause.Target(key: "ai_video"), .aiVideo)
        XCTAssertEqual(ProcessingPause.Target(key: "aiVideo"), .aiVideo)
        XCTAssertEqual(ProcessingPause.Target(key: "scans"), .scans)
        XCTAssertNil(ProcessingPause.Target(key: "gpu"))
    }

    func testTheMenuSaysWhatEachFreesAndTheGraphicsCardOnlyWhereThereIsOne() {
        XCTAssertEqual(ProcessingPause.Target.allCases.map { $0.label(gpuHere: true) },
                       ["All", "Scanning (finding new photos)", "AI and video (frees the graphics card)"])
        XCTAssertEqual(ProcessingPause.Target.allCases.map { $0.label(gpuHere: false) },
                       ["All", "Scanning (finding new photos)", "AI and video"])
    }

    func testTheStatusLineForTheGroups() {
        let now = at("2026-12-22T02:00:00Z")  // 6:00 pm in Los Angeles
        func line(_ groups: [ProcessingPause.Target: Int], gpuHere: Bool = false, finishing: Int = 0,
                  live: Bool = true) -> String {
            plain(ProcessingStatus(live: live, state: "partly", pausedAll: false, endsIn: 0, groups: groups,
                                   gpuHere: gpuHere, aiVideoRunning: finishing)
                .line(readAt: now, now: now, calendar: calendar, locale: locale))
        }
        XCTAssertEqual(line([.aiVideo: 7200]), "AI and video paused until 8:00 PM")
        XCTAssertEqual(line([.aiVideo: ProcessingPause.forever]), "AI and video paused")
        XCTAssertEqual(line([.scans: 3600]), "Scanning paused until 7:00 PM")
        XCTAssertEqual(line([.aiVideo: 7200, .scans: 3600]),
                       "Scanning paused until 7:00 PM; AI and video paused until 8:00 PM")
        // While what it holds finishes, on a server with a graphics card: that it's being freed.
        XCTAssertEqual(line([.aiVideo: 7200], gpuHere: true, finishing: 1),
                       "Freeing the graphics card: 1 job finishing")
        XCTAssertEqual(line([.aiVideo: 7200], gpuHere: true, finishing: 2),
                       "Freeing the graphics card: 2 jobs finishing")
        XCTAssertEqual(line([.aiVideo: 7200], gpuHere: false, finishing: 1), "AI and video paused until 8:00 PM")
        XCTAssertEqual(line([.aiVideo: 7200], gpuHere: true, finishing: 0), "AI and video paused until 8:00 PM")
        XCTAssertEqual(line([.aiVideo: 7200], gpuHere: true, finishing: 1, live: false),
                       "AI and video paused until 8:00 PM")
        // Partly paused another way: as before.
        XCTAssertEqual(line([:]), "Partly paused")
        // Pause all on too: Pause all's line, as before.
        XCTAssertEqual(plain(ProcessingStatus(live: true, state: "paused", pausedAll: true, endsIn: 3600,
                                              groups: [.aiVideo: 7200])
            .line(readAt: now, now: now, calendar: calendar, locale: locale)), "Paused until 7:00 PM")
    }

    func testWhatStaysPausedNamesAGroupOnceNotEachThingItHolds() {
        let status = ProcessingStatus(
            live: true, state: "paused", pausedAll: true, endsIn: 3600,
            switches: [.init(target: "lumiverb.image.faces", title: "Faces", paused: true, endsIn: 7200,
                             heldBy: "ai_video"),
                       .init(target: "lumiverb.image.text", title: "Text in photos", paused: true,
                             endsIn: ProcessingPause.forever, heldBy: "ai_video"),  // its own, longer
                       .init(target: "lumiverb.capture_time", title: "Capture time", paused: true, endsIn: 3600)],
            libraries: [.init(libraryId: "lib_1", name: "Beach", paused: true, endsIn: 3600)],
            groups: [.aiVideo: 7200, .scans: 1800])  // Scanning ends first: nothing of it stays
        XCTAssertEqual(status.staysPaused, ["“AI and video”", "Text in photos"])
        XCTAssertEqual(status.staysPausedLine, "“AI and video” and Text in photos stay paused.")
        let both = ProcessingStatus(live: true, state: "paused", pausedAll: true, endsIn: 3600,
                                    groups: [.aiVideo: 7200, .scans: ProcessingPause.forever])
        XCTAssertEqual(both.staysPausedLine, "“Scanning” and “AI and video” stay paused.")
    }
}
