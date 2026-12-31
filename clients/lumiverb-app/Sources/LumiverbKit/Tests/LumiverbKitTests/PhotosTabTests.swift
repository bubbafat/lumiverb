import XCTest
@testable import LumiverbKit

/// Which libraries the iPhone's Photos shows together, and Memories' cards
/// of earlier years.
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
        mix.show("b", false)
        XCTAssertEqual(mix.only(of: all), ["a", "c"])
        XCTAssertFalse(mix.shows("b"))
        // One shared later is in it.
        XCTAssertEqual(mix.only(of: all + [try library("d")]), ["a", "c", "d"])
        mix.show("b", true)
        XCTAssertEqual(mix, PhotosMix())
    }

    func testEveryLibraryCanBeLeftOut() throws {
        let all = try ["a", "b"].map { try library($0) }
        var mix = PhotosMix()
        mix.show("a", false)
        mix.show("b", false)
        XCTAssertEqual(mix.shown(of: all).count, 0)
        XCTAssertEqual(mix.only(of: all), [], "nothing, not every library")
        XCTAssertEqual(mix.only(of: all + [try library("c")]), ["c"], "one shared since is on")
        mix.showAll(all)
        XCTAssertEqual(mix, PhotosMix())
    }

    func testItIsKeptOnThisPhoneAndAnotherServersStaysAsItWas() throws {
        let defaults = try XCTUnwrap(UserDefaults(suiteName: "PhotosTabTests"))
        defer { defaults.removePersistentDomain(forName: "PhotosTabTests") }
        XCTAssertEqual(PhotosMix.saved(in: defaults), PhotosMix())
        let (home, demo) = (try ["a", "b"].map { try library($0) }, try ["x", "y"].map { try library($0) })
        var mix = PhotosMix()
        mix.show("a", false)
        mix.show("x", false)
        mix.save(in: defaults)
        let kept = PhotosMix.saved(in: defaults)
        XCTAssertEqual(kept.only(of: home), ["b"])
        XCTAssertEqual(kept.only(of: demo), ["y"])
        mix.showAll(home)
        XCTAssertEqual(mix.only(of: demo), ["y"])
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

    // MARK: - Memories

    func testTheAppsOwnCollectionsSayWhatIsInThem() {
        XCTAssertEqual(BuiltInCollection.allCases.map(\.name),
                       ["Favorites", "Recently Added", "Memories", "People"], "in the order they are listed")
        XCTAssertEqual(BuiltInCollection.memories.said, "This week in past years",
                       "the name alone doesn't say these are from earlier years")
        XCTAssertEqual(Set(BuiltInCollection.allCases.map(\.id)).count, BuiltInCollection.allCases.count)
    }

    // MARK: - Recently Added

    func testRecentlyAddedIsTheListInAnotherOrder() {
        var filter = BrowseFilter.newestAdded
        XCTAssertEqual(filter.sortField, "created_at")
        XCTAssertEqual(filter.sortDirection, "desc", "the newest first")
        filter.sortField = "taken_at"
        XCTAssertEqual(filter, BrowseFilter(), "and nothing is left out of it")
    }

    func testAClipIsAddedOnThisDevicesDay() {
        // Half past eight in the evening of the 28th in New York.
        let evening = "2026-12-29T01:30:00.123456+00:00"
        let newYork = TimeZone(identifier: "America/New_York")!
        XCTAssertEqual(addedInOwnClock(evening, zone: newYork), "2026-12-28T20:30:00Z")
        XCTAssertEqual(addedInOwnClock(evening, zone: TimeZone(identifier: "UTC")!), "2026-12-29T01:30:00Z")
        XCTAssertNil(addedInOwnClock("soon"))
        let days = bucketByDate([evening], dateString: { addedInOwnClock($0, zone: newYork) }, assetId: { $0 })
        XCTAssertEqual(days.map(\.dateISO), ["2026-12-28"], "the day a grid lists it under")
        XCTAssertEqual(days.first?.label, "Monday, December 28, 2026")
    }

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
