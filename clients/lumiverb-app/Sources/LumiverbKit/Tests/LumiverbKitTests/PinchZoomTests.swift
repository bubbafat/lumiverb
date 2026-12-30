import XCTest
@testable import LumiverbKit

/// A photo pinched larger in the photo viewer: how far it may be moved.
final class PinchZoomTests: XCTestCase {
    /// A tall page, and a wide photo fitted in it: 300 high, with 250 of
    /// black above and below, and none beside it.
    private let page = CGSize(width: 400, height: 800)
    private let wide = CGSize(width: 4000, height: 3000)

    func testFittedWholeNothingMoves() {
        XCTAssertEqual(PinchZoom.margin(page: page, photo: wide, zoom: 1), .zero)
    }

    /// Twice the size it is 600 high, still less than the page: it moves
    /// across, to its edges, and stays in the middle up and down.
    func testAPhotoStillShorterThanThePageStaysInTheMiddle() {
        let margin = PinchZoom.margin(page: page, photo: wide, zoom: 2)
        XCTAssertEqual(margin.width, 0)
        XCTAssertEqual(margin.height, -400)
    }

    /// Four times the size it is 1200 high: it moves up and down as far as
    /// its own top and bottom, 1000 in from the page's.
    func testAPhotoTallerThanThePageStopsAtItsOwnEdges() {
        let margin = PinchZoom.margin(page: page, photo: wide, zoom: 4)
        XCTAssertEqual(margin.width, 0)
        XCTAssertEqual(margin.height, -1000)
    }

    func testATallPhotoInAWidePageIsTheSameTurned() {
        let margin = PinchZoom.margin(
            page: CGSize(width: 800, height: 400), photo: CGSize(width: 3000, height: 4000), zoom: 4
        )
        XCTAssertEqual(margin.width, -1000)
        XCTAssertEqual(margin.height, 0)
    }

    func testAPhotoOfThePagesShapeMovesToThePagesEdges() {
        XCTAssertEqual(PinchZoom.margin(page: page, photo: CGSize(width: 200, height: 400), zoom: 3), .zero)
    }

    func testBeforeItsSizeIsKnownTheWholePageMoves() {
        XCTAssertEqual(PinchZoom.margin(page: page, photo: nil, zoom: 3), .zero)
        XCTAssertEqual(PinchZoom.margin(page: page, photo: .zero, zoom: 3), .zero)
    }

    /// Held smaller than whole by the fingers, it sits in the middle.
    func testPinchedSmallerItStaysInTheMiddle() {
        let margin = PinchZoom.margin(page: page, photo: wide, zoom: 0.5)
        XCTAssertEqual(margin.width, 100)
        XCTAssertEqual(margin.height, 200)
    }

    func testAPageWithNoSizeMovesNothing() {
        XCTAssertEqual(PinchZoom.margin(page: .zero, photo: wide, zoom: 2), .zero)
    }

    func testTwoTapsBringUpThePartAroundThem() {
        let part = PinchZoom.part(around: CGPoint(x: 100, y: 400), of: page, zoom: 2)
        XCTAssertEqual(part, CGRect(x: 0, y: 200, width: 200, height: 400))
    }

    func testAHairOffWholeIsNotLarger() {
        XCTAssertFalse(PinchZoom.isLarger(1))
        XCTAssertFalse(PinchZoom.isLarger(1.005))
        XCTAssertTrue(PinchZoom.isLarger(1.5))
    }
}
