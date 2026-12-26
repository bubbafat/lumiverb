import XCTest
@testable import LumiverbKit

final class KeptDownloadsTests: XCTestCase {
    func testTheRoomForPicturesIsTheChoiceInSettings() throws {
        let name = "picture-room-\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: name))
        defer { defaults.removePersistentDomain(forName: name) }
        XCTAssertEqual(PictureRoom.bytes(in: defaults), 200_000_000)
        defaults.set(1_000, forKey: PictureRoom.key)
        XCTAssertEqual(PictureRoom.bytes(in: defaults), 1_000_000_000)
        XCTAssertTrue(PictureRoom.choicesMB.contains(PictureRoom.usualMB))
    }

    func testNothingOfAServersIsLeft() throws {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        let temporary = folder.appendingPathComponent("tmp")
        let previews = temporary.appendingPathComponent("lumiverb-previews")
        try FileManager.default.createDirectory(at: previews, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: folder) }
        try Data("shared".utf8).write(to: temporary.appendingPathComponent("IMG_1.jpg"))
        try Data("video".utf8).write(to: previews.appendingPathComponent("a.mp4"))
        let web = URLCache(memoryCapacity: 1_000_000, diskCapacity: 0)
        let request = URLRequest(url: URL(string: "https://photos.example.com/v1/assets/a")!)
        let response = HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: nil)!
        web.storeCachedResponse(CachedURLResponse(response: response, data: Data("a".utf8)), for: request)
        XCTAssertNotNil(web.cachedResponse(for: request))

        XCTAssertEqual(KeptDownloads.size(web: web, temporary: temporary), "shared".utf8.count + "video".utf8.count)

        KeptDownloads.removeAll(web: web, temporary: temporary)
        XCTAssertEqual(KeptDownloads.size(web: web, temporary: temporary), 0)

        XCTAssertNil(web.cachedResponse(for: request))
        XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: temporary.path), [])
    }
}
