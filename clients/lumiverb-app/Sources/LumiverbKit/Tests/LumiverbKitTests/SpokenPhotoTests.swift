import XCTest
@testable import LumiverbKit

/// What VoiceOver says of a photo or a video.
final class SpokenPhotoTests: XCTestCase {
    private let taken = "2026-12-28T16:00:00Z"

    func testAPhotoSaysWhenItWasTakenAndWhatIsInIt() throws {
        let when = try XCTUnwrap(takenAtText(taken, date: .long, time: .short))
        XCTAssertEqual(
            spokenPhoto(isVideo: false, taken: taken, about: "A garden path with roses"),
            "Photo, \(when), A garden path with roses")
    }

    func testAVideoSaysItsLength() {
        XCTAssertEqual(spokenPhoto(isVideo: true, seconds: 10), "Video, 0:10")
        // Only a video has one.
        XCTAssertEqual(spokenPhoto(isVideo: false, seconds: 10), "Photo")
    }

    func testWhatIsNotKnownIsLeftOut() {
        XCTAssertEqual(spokenPhoto(isVideo: false), "Photo")
        XCTAssertEqual(spokenPhoto(isVideo: true), "Video")
        XCTAssertEqual(spokenPhoto(isVideo: false, taken: "not a date", about: ""), "Photo")
    }
}
