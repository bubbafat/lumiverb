import XCTest
@testable import LumiverbKit

/// Which libraries the iPhone's Photos shows together, and its cards of
/// earlier years.
final class PhotosTabTests: XCTestCase {

    private func library(_ id: String, _ more: String = "") throws -> Library {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(Library.self, from: Data(
            #"{"library_id": "\#(id)", "name": "\#(id)", "root_path": "/"\#(more)}"#.utf8))
    }

    // MARK: - Which libraries

    func testEveryLibraryIsShownUntilOneIsLeftOut() throws {
        let all = try ["a", "b", "c"].map { try library($0) }
        var mix = PhotosMix()
        XCTAssertNil(mix.only(of: all), "asked for as every library")
        mix.show("b", false, of: all)
        XCTAssertEqual(mix.only(of: all), ["a", "c"])
        XCTAssertFalse(mix.shows("b", of: all))
        // One shared later is in it.
        XCTAssertEqual(mix.only(of: all + [try library("d")]), ["a", "c", "d"])
        mix.show("b", true, of: all)
        XCTAssertEqual(mix, PhotosMix())
    }

    func testTheLastOneShownStays() throws {
        let all = try ["a", "b"].map { try library($0) }
        var mix = PhotosMix()
        mix.show("a", false, of: all)
        mix.show("b", false, of: all)
        XCTAssertEqual(mix.only(of: all), ["b"])
    }

    func testWithTheOnesShownGoneItIsAllOfThemAgain() throws {
        let (a, b, c) = (try library("a"), try library("b"), try library("c"))
        var mix = PhotosMix()
        mix.show("a", false, of: [a, b, c])
        mix.show("b", false, of: [a, b, c])
        XCTAssertNil(mix.only(of: [a, b]), "c was deleted")
        // Now a switch says what's on screen, not what was chosen before.
        mix.show("a", false, of: [a, b])
        XCTAssertEqual(mix.only(of: [a, b]), ["b"])
    }

    func testItIsKeptOnThisPhoneAndAnotherServersStaysAsItWas() throws {
        let defaults = try XCTUnwrap(UserDefaults(suiteName: "PhotosTabTests"))
        defer { defaults.removePersistentDomain(forName: "PhotosTabTests") }
        XCTAssertEqual(PhotosMix.saved(in: defaults), PhotosMix())
        let (home, demo) = (try ["a", "b"].map { try library($0) }, try ["x", "y"].map { try library($0) })
        var mix = PhotosMix()
        mix.show("a", false, of: home)
        mix.show("x", false, of: demo)
        mix.save(in: defaults)
        let kept = PhotosMix.saved(in: defaults)
        XCTAssertEqual(kept.only(of: home), ["b"])
        XCTAssertEqual(kept.only(of: demo), ["y"])
    }

    // MARK: - Reading a library in

    func testALibraryIsReadInUntilItsFirstFullScan() throws {
        func said(_ state: String, _ last: String) throws -> Bool {
            try library("a", #", "checked_in": {"client": "this server", "state": "\#(state)", "last_full_scan_at": \#(last)}"#)
                .isReadingIn
        }
        XCTAssertTrue(try said("scanning", "null"))
        XCTAssertFalse(try said("scanning", #""2026-12-26T10:00:00+00:00""#), "looking for new files")
        XCTAssertFalse(try said("away", "null"))
        XCTAssertFalse(try library("a").isReadingIn, "its reader hasn't said anything yet")
    }

    // MARK: - Around this week

    private func year(_ from: String, _ to: String, count: Int, videos: Int) -> YearAround {
        YearAround(year: 2019, dateFrom: from, dateTo: to, count: count, videos: videos, coverAssetId: "a")
    }

    func testAYearsCardSaysWhenAndHowMany() {
        XCTAssertEqual(year("2019-12-20", "2019-12-31", count: 38, videos: 0).name, "2019")
        XCTAssertEqual(year("2019-12-30", "2020-01-02", count: 38, videos: 0).name, "2019 – 2020")
        XCTAssertEqual(year("2020-01-01", "2020-01-01", count: 1, videos: 0).name, "Jan 2020", "2020 may have a card of its own")
        XCTAssertEqual(year("2019-12-20", "2019-12-31", count: 1, videos: 0).said, "1 photo")
        XCTAssertEqual(year("2019-12-20", "2019-12-31", count: 2, videos: 2).said, "2 videos")
        XCTAssertEqual(year("2019-12-20", "2019-12-31", count: 38, videos: 3).said, "38 photos and videos")
        XCTAssertEqual(year("2019-12-20", "2019-12-31", count: 1, videos: 0).filter.toLeafFilters().map(\.value),
                       ["2019-12-20,2019-12-31"])
    }

    func testTheYearsAreAskedForInTheLibrariesShown() async throws {
        defer { MockURLProtocol.requestHandler = nil }
        let token = UUID().uuidString
        nonisolated(unsafe) var asked: [URLQueryItem] = []
        MockURLProtocol.requestHandler = { request in
            let ours = request.value(forHTTPHeaderField: "Authorization")?.hasSuffix(token) == true
                && request.url!.path == "/v1/query/around"
            if ours { asked = URLComponents(url: request.url!, resolvingAgainstBaseURL: false)?.queryItems ?? [] }
            let json = #"{"years": [{"year": 2019, "date_from": "2019-12-20", "date_to": "2019-12-28", "count": 3, "videos": 1, "cover_asset_id": "c"}]}"#
            return (HTTPURLResponse(url: request.url!, statusCode: ours ? 200 : 401, httpVersion: nil,
                                    headerFields: ["Content-Type": "application/json"])!, Data(json.utf8))
        }
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [MockURLProtocol.self]
        let client = APIClient(baseURL: URL(string: "https://photos.example")!,
                               session: URLSession(configuration: config), accessToken: token)
        let found = try await client.yearsAround("2026-12-26", in: ["a", "b"])
        XCTAssertEqual(found, [YearAround(year: 2019, dateFrom: "2019-12-20", dateTo: "2019-12-28",
                                          count: 3, videos: 1, coverAssetId: "c")])
        XCTAssertEqual(asked.map { "\($0.name)=\($0.value ?? "")" }, ["day=2026-12-26", "library_id=a", "library_id=b"])
    }
}
