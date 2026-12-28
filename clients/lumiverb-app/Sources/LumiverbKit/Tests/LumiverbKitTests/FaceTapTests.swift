import XCTest
@testable import LumiverbKit

/// A face's sheet opens on a tap on that face, so a face a few points
/// across in a wide photo has to be something a finger can hit, and a tap
/// between two close faces has to mean the one it's on.
final class FaceTapTests: XCTestCase {

    private func box(_ x: CGFloat, _ y: CGFloat, _ side: CGFloat) -> CGRect {
        CGRect(x: x, y: y, width: side, height: side)
    }

    func testASmallFaceAnswersTapsAroundIt() {
        let area = FaceTap.area(of: box(100, 100, 12))
        XCTAssertEqual(area, CGRect(x: 84, y: 84, width: 44, height: 44))
        XCTAssertEqual(area.midX, box(100, 100, 12).midX)
    }

    func testALargeFaceAnswersInItsOwnBox() {
        XCTAssertEqual(FaceTap.area(of: box(10, 20, 120)), box(10, 20, 120))
    }

    func testOnlyTheShortSideOfANarrowFaceGrows() {
        let narrow = CGRect(x: 50, y: 50, width: 20, height: 80)
        XCTAssertEqual(FaceTap.area(of: narrow), CGRect(x: 38, y: 50, width: 44, height: 80))
    }

    func testATapBesideASmallFaceMeansIt() {
        let faces = [(id: "small", box: box(100, 100, 12))]
        XCTAssertEqual(FaceTap.face(at: CGPoint(x: 90, y: 120), of: faces), "small")
    }

    func testATapAwayFromEveryFaceMeansNone() {
        let faces = [(id: "small", box: box(100, 100, 12))]
        XCTAssertNil(FaceTap.face(at: CGPoint(x: 200, y: 200), of: faces))
        XCTAssertNil(FaceTap.face(at: CGPoint(x: 0, y: 0), of: [(id: String, box: CGRect)]()))
    }

    func testATapOnAFaceMeansItThoughItsNeighboursAreaReachesThere() {
        // Two faces side by side, each 30 points: the left one's grown
        // area reaches 7 points into the right one's box.
        let faces = [(id: "left", box: box(100, 100, 30)), (id: "right", box: box(132, 100, 30))]
        XCTAssertEqual(FaceTap.face(at: CGPoint(x: 134, y: 115), of: faces), "right")
        XCTAssertEqual(FaceTap.face(at: CGPoint(x: 128, y: 115), of: faces), "left")
    }

    func testATapBetweenTwoFacesMeansTheNearer() {
        let faces = [(id: "left", box: box(100, 100, 12)), (id: "right", box: box(130, 100, 12))]
        XCTAssertEqual(FaceTap.face(at: CGPoint(x: 116, y: 106), of: faces), "left")
        XCTAssertEqual(FaceTap.face(at: CGPoint(x: 127, y: 106), of: faces), "right")
    }

    func testATapInAFaceInsideAnotherMeansTheNearerCentre() {
        // A small face drawn inside a large one's box.
        let faces = [(id: "large", box: box(0, 0, 200)), (id: "small", box: box(150, 150, 20))]
        XCTAssertEqual(FaceTap.face(at: CGPoint(x: 160, y: 160), of: faces), "small")
        XCTAssertEqual(FaceTap.face(at: CGPoint(x: 100, y: 100), of: faces), "large")
    }
}
