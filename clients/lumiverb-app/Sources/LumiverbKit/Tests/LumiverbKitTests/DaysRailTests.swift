import XCTest
@testable import LumiverbKit

/// Where a list's days are along the edge its handle moves on.
final class DaysRailTests: XCTestCase {
    private func rail(_ days: [(String, Int)]) -> DaysRail? {
        DaysRail(days.map { DaysRail.Day(day: $0.0, count: $0.1) })
    }

    func testAListWithinOneMonthHasNone() {
        XCTAssertNil(rail([]))
        XCTAssertNil(rail([("2024-06-04", 900), ("2024-06-01", 3)]))
        XCTAssertNil(rail([("2024-06-04", 900), ("2024-05-01", 0)]))
    }

    /// 90 of 100 clips in one month of three: half goes by the count, half by the month.
    func testABusyMonthLeavesRoomForTheQuietOnes() throws {
        let rail = try XCTUnwrap(rail([("2025-01-19", 60), ("2025-01-02", 30), ("2018-06-01", 5), ("2011-03-05", 5)]))
        XCTAssertEqual(rail.years.map(\.year), ["2025", "2018", "2011"])
        let january = 0.9 / 2 + 1.0 / 6
        for (year, place) in zip(rail.years, [0, january, january + (1 - january) / 2]) {
            XCTAssertEqual(year.place, place, accuracy: 1e-9, year.year)
        }
    }

    func testAPlaceIsAPointAndBack() throws {
        let rail = try XCTUnwrap(rail([("2025-01-19", 60), ("2025-01-02", 30), ("2018-06-01", 5), ("2011-03-05", 5)]))
        XCTAssertEqual(rail.point(at: 0), .init(day: "2025-01-19", part: 0))
        XCTAssertEqual(rail.point(at: 1), .init(day: "2011-03-05", part: 1))
        for place in stride(from: 0.0, through: 1, by: 0.01) {
            XCTAssertEqual(rail.place(of: rail.point(at: place)), place, accuracy: 1e-9)
        }
        // Past either end.
        XCTAssertEqual(rail.point(at: -1), .init(day: "2025-01-19", part: 0))
        XCTAssertEqual(rail.point(at: 2), .init(day: "2011-03-05", part: 1))
    }

    func testADayItDoesntHaveIsWhereTheOneBeforeItBegins() throws {
        let rail = try XCTUnwrap(rail([("2025-01-19", 60), ("2018-06-01", 5)]))
        XCTAssertEqual(rail.place(of: .init(day: "2026-01-01", part: 0.5)), 0)
        XCTAssertEqual(rail.place(of: .init(day: "2020-01-01", part: 0.5)), rail.place(of: .init(day: "2018-06-01")))
        XCTAssertEqual(rail.place(of: .init(day: "2001-01-01")), 1)
        XCTAssertEqual(rail.place(of: .init(day: "")), 1, "those with no date come last")
    }

    func testAMonthAtATime() throws {
        let rail = try XCTUnwrap(rail([("2025-01-19", 60), ("2025-01-02", 30), ("2018-06-09", 5), ("2018-06-01", 5), ("2011-03-05", 5)]))
        XCTAssertEqual(rail.month(after: "2025-01-02", by: 1), "2018-06-09")
        XCTAssertEqual(rail.month(after: "2018-06-01", by: 1), "2011-03-05")
        XCTAssertNil(rail.month(after: "2011-03-05", by: 1))
        XCTAssertEqual(rail.month(after: "2011-03-05", by: -1), "2018-06-09")
        XCTAssertNil(rail.month(after: "2025-01-02", by: -1))
        XCTAssertEqual(rail.month(after: "", by: -1), "2011-03-05", "from those with no date")
        XCTAssertNil(rail.month(after: "", by: 1))
    }
}
