import XCTest
@testable import LumiverbKit

final class SavedServersTests: XCTestCase {

    private var suite: String!
    private var defaults: UserDefaults!

    override func setUp() {
        super.setUp()
        suite = "SavedServersTests-\(UUID().uuidString)"
        defaults = UserDefaults(suiteName: suite)
    }

    override func tearDown() {
        defaults.removePersistentDomain(forName: suite)
        super.tearDown()
    }

    func testFreshInstallOffersOnlyTheDemo() {
        let servers = SavedServers.load(from: defaults)
        XCTAssertEqual(servers.added, [])
        XCTAssertNil(servers.lastUsed)
    }

    /// An update from the app that kept one address keeps offering it.
    func testUpdateKeepsTheServerAlreadyUsed() {
        defaults.set("https://Photos.Example.com/", forKey: "serverURL")

        let servers = SavedServers.load(from: defaults)
        XCTAssertEqual(servers.added, ["https://photos.example.com"])
        XCTAssertEqual(servers.lastUsed, "https://photos.example.com")

        servers.save(to: defaults)
        XCTAssertNil(defaults.string(forKey: "serverURL"))
        XCTAssertEqual(SavedServers.load(from: defaults), servers)
    }

    func testUpdateFromTheDemoAddsNothing() {
        defaults.set("https://try.lumiverb.io", forKey: "serverURL")
        let servers = SavedServers.load(from: defaults)
        XCTAssertEqual(servers.added, [])
        XCTAssertEqual(servers.lastUsed, SavedServers.demo)
    }

    func testUnreadableOldAddressIsDropped() {
        defaults.set("ftp://nope", forKey: "serverURL")
        XCTAssertEqual(SavedServers.load(from: defaults), SavedServers())
    }

    func testSignedInAddsOnceAndRemembersTheLast() {
        var servers = SavedServers()
        servers.signedIn(to: "photos.example.com")
        servers.signedIn(to: "http://media.local:8080")
        servers.signedIn(to: "https://photos.example.com/")
        XCTAssertEqual(servers.added, ["https://photos.example.com", "http://media.local:8080"])
        XCTAssertEqual(servers.lastUsed, "https://photos.example.com")

        servers.signedIn(to: SavedServers.demo)
        XCTAssertEqual(servers.added.count, 2, "the demo is offered, never added")
        XCTAssertEqual(servers.lastUsed, SavedServers.demo)

        servers.save(to: defaults)
        XCTAssertEqual(SavedServers.load(from: defaults), servers)
    }

    func testRemove() {
        var servers = SavedServers()
        servers.signedIn(to: "https://a.example.com")
        servers.signedIn(to: "https://b.example.com")
        servers.remove("https://a.example.com")
        XCTAssertEqual(servers.added, ["https://b.example.com"])
        XCTAssertEqual(servers.lastUsed, "https://b.example.com")
        servers.remove("https://b.example.com")
        XCTAssertEqual(servers.added, [])
        XCTAssertNil(servers.lastUsed)
    }

    func testLoadDropsWhatDoesntBelong() {
        defaults.set(["https://a.example.com", "https://A.example.com/", SavedServers.demo, "nonsense://x"],
                     forKey: "servers")
        defaults.set("https://gone.example.com", forKey: "lastServer")
        let servers = SavedServers.load(from: defaults)
        XCTAssertEqual(servers.added, ["https://a.example.com"])
        XCTAssertNil(servers.lastUsed)
    }

    func testNormalize() {
        let cases: [(String, String?)] = [
            ("photos.example.com", "https://photos.example.com"),
            ("  https://photos.example.com/  ", "https://photos.example.com"),
            ("HTTP://Media.Local:8080/", "http://media.local:8080"),
            ("https://try.lumiverb.io:443", SavedServers.demo),
            ("http://media.local:80/", "http://media.local"),
            ("https://example.com:80", "https://example.com:80"),
            ("https://example.com/lumiverb/", "https://example.com/lumiverb"),
            ("https://me:secret@example.com", "https://example.com"),
            ("https://example.com/?a=1#top", "https://example.com"),
            ("ftp://example.com", nil),
            ("https://", nil),
            ("", nil),
            ("   ", nil),
        ]
        for (typed, expected) in cases {
            XCTAssertEqual(SavedServers.normalize(typed), expected, typed)
        }
    }

    func testLabel() {
        XCTAssertEqual(SavedServers.label(for: "https://photos.example.com"), "photos.example.com")
        XCTAssertEqual(SavedServers.label(for: "http://media.local:8080"), "http://media.local:8080")
        XCTAssertEqual(SavedServers.label(for: "https://example.com/lumiverb"), "example.com/lumiverb")
    }

    // MARK: - A server that only answers without encryption

    func testOnlyAServerAtHomeIsTriedWithoutEncryption() {
        let cases: [(String, [String])] = [
            ("https://studio:6464", ["http://studio:6464"]),
            ("https://studio.local", ["http://studio.local", "http://studio.local:6464"]),
            ("https://studio.tail1234.ts.net:6464", ["http://studio.tail1234.ts.net:6464"]),
            ("https://192.168.1.20:6464", ["http://192.168.1.20:6464"]),
            ("https://172.31.0.2:1", ["http://172.31.0.2:1"]),
            ("https://100.100.1.1:1", ["http://100.100.1.1:1"]),
            ("https://[fd00::2]:6464", ["http://[fd00::2]:6464"]),
            ("https://photos.example.com", []), ("https://notlocal.example", []), ("https://xlocal", ["http://xlocal", "http://xlocal:6464"]),
            ("https://8.8.8.8:6464", []), ("https://172.32.0.2:1", []), ("https://100.63.0.1:1", []),
            ("https://192.168.1.example:1", []), ("https://[2001:db8::1]:6464", []),
            ("https://studio.local.example.com", []),
            // Numbers written another way, as the system reads them: on the internet, and at home.
            ("https://1572395042", []), ("https://0x5db8d822:1", []), ("https://010.1.2.3:1", []),
            ("https://3232235796:1", ["http://3232235796:1"]),
            ("http://studio:6464", []), // already without
        ]
        for (server, expected) in cases {
            XCTAssertEqual(SavedServers.withoutEncryption(server), expected, server)
        }
    }

    func testThePlainAddressIsOnlyOfferedWhereLumiverbAnswers() async {
        let failed = APIError.networkError("An SSL error has occurred.")
        var asked: [String] = []
        let found = await SavedServers.plainAddress(insteadOf: "https://studio", after: failed) {
            asked.append($0)
            return $0.hasSuffix(":6464")
        }
        XCTAssertEqual(found, "http://studio:6464")
        XCTAssertEqual(asked, ["http://studio", "http://studio:6464"])
        let nobody = await SavedServers.plainAddress(insteadOf: "https://studio", after: failed) { _ in false }
        XCTAssertNil(nobody)
        // One that answered was the right address: a wrong password is no reason to send it in the clear.
        for error in [APIError.unauthorized("no"), .serverError(statusCode: 500, message: "x"), .appTooOld] {
            let offered = await SavedServers.plainAddress(insteadOf: "https://studio", after: error) { _ in
                XCTFail("asked"); return true
            }
            XCTAssertNil(offered)
        }
    }
}
