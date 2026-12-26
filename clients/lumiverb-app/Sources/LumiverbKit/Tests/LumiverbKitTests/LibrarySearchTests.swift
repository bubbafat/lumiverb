import XCTest
@testable import LumiverbKit

/// What each tab lists and searches, a filter changed while the list is
/// loading, and choosing a day that isn't all listed yet.
@MainActor
final class LibrarySearchTests: XCTestCase {

    private final class Context: BrowseAppContext {
        let client: APIClient?
        var libraries: [Library] = []
        var embeddingModelId = "a-model"
        var embeddingModelVersion = "1"
        init(client: APIClient) { self.client = client }
    }

    /// Answers /v1/query; keeps what each asked for, as its `f` values, and
    /// its page size. Only its own test's: another's list may still be loading.
    private final class Server: @unchecked Sendable {
        let token = UUID().uuidString
        struct Asked { let filters: Set<String>; let limit: String?; let after: String? }
        private let lock = NSLock()
        private var kept: [Asked] = []
        /// What a query's answer is: its clips' (id, day) and next cursor.
        var answer: (@Sendable (Asked) -> (clips: [(String, String)], next: String?)?)?
        /// What /v1/query/days answers, and what each asked for.
        var days: [(String, Int)] = []
        private var keptForDays: [Set<String>] = []
        var askedForDays: [Set<String>] { lock.withLock { keptForDays } }

        var asked: [Asked] { lock.withLock { kept } }

        func answer(_ request: URLRequest) -> (HTTPURLResponse, Data) {
            let items = URLComponents(url: request.url!, resolvingAgainstBaseURL: false)?.queryItems ?? []
            var status = 200
            var json = "[]"
            if request.value(forHTTPHeaderField: "Authorization")?.hasSuffix(token) != true {
                (status, json) = (401, "{}")
            } else if request.url!.path == "/v1/query" {
                let one = Asked(filters: Set(items.filter { $0.name == "f" }.compactMap(\.value)),
                                limit: items.first { $0.name == "limit" }?.value,
                                after: items.first { $0.name == "after" }?.value)
                lock.withLock { kept.append(one) }
                if let given = answer?(one) {
                    let clips = given.clips.map { id, day in
                        #"{"asset_id": "\#(id)", "library_id": "l1", "library_name": "One", "rel_path": "\#(id).jpg", "file_size": 1, "media_type": "image", "status": "described", "taken_at": \#(day.isEmpty ? "null" : "\"\(day)T12:00:00+00:00\"")}"#
                    }
                    let next = given.next.map { "\"\($0)\"" } ?? "null"
                    json = #"{"items": [\#(clips.joined(separator: ","))], "next_cursor": \#(next)}"#
                } else {
                    (status, json) = (500, #"{"error": {"code": "x", "message": "no"}}"#)
                }
            } else if request.url!.path == "/v1/query/days" {
                lock.withLock { keptForDays.append(Set(items.filter { $0.name == "f" }.compactMap(\.value))) }
                let all = days.map { #"{"day": "\#($0.0)", "count": \#($0.1)}"# }
                json = #"{"days": [\#(all.joined(separator: ","))], "undated": 1}"#
            }
            return (HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil,
                                    headerFields: ["Content-Type": "application/json"])!, Data(json.utf8))
        }
    }

    /// It stays when its test ends: a list nobody waited for may still be
    /// starting, and a request with nothing to answer it fails the next test.
    private let server = Server()

    private func state(_ scope: BrowseScope, library: String? = nil) -> BrowseState {
        let server = server
        MockURLProtocol.requestHandler = { server.answer($0) }
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [MockURLProtocol.self]
        let client = APIClient(baseURL: URL(string: "https://photos.example")!,
                               session: URLSession(configuration: config), accessToken: server.token)
        let state = BrowseState(appContext: Context(client: client), scope: scope)
        state.selectedLibraryId = library
        return state
    }

    private func wait(_ what: String, until done: () -> Bool) async {
        for _ in 0..<300 where !done() { try? await Task.sleep(for: .milliseconds(10)) }
        XCTAssertTrue(done(), what)
    }

    // MARK: - What's searched

    func testALibrarysPageSearchesOnlyIt() async {
        server.answer = { _ in ([("a", "2024-06-04")], nil) }
        let state = state(.openLibrary, library: "l1")
        state.filters.mediaType = "video"
        await state.search(for: " cards ")
        // The page's own list may be asked for at the same time.
        XCTAssertTrue(server.asked.map(\.filters).contains(["library:l1", "media:video", "query:cards"]))
        XCTAssertFalse(server.asked.map(\.filters).contains { !$0.contains("library:l1") })
        XCTAssertEqual(state.wordsSearched, "cards")
        XCTAssertEqual(state.searchResults.map(\.assetId), ["a"])
    }

    func testTheMacsSearchStillCoversEveryLibrary() async {
        server.answer = { _ in ([], nil) }
        let state = state(.libraryButSearchesAll, library: "l1")
        await state.search(for: "cards")
        XCTAssertEqual(server.asked.last?.filters, ["query:cards"])
    }

    func testTheSearchTabListsEveryLibraryOnceSomethingIsChosen() async {
        server.answer = { _ in ([("a", "2024-06-04")], nil) }
        let state = state(.everyLibrary)
        await state.loadNextPage()
        XCTAssertTrue(server.asked.isEmpty, "nothing chosen, nothing listed")
        state.filters.favorite = true
        await wait("listed") { !state.assets.isEmpty }
        XCTAssertEqual(server.asked.map(\.filters), [["favorite:yes"]])
    }

    func testALibrarysSearchCarriesOnToEveryLibrary() async {
        server.answer = { _ in ([("a", "2024-06-04")], nil) }
        let page = state(.openLibrary, library: "l1")
        page.filters.mediaType = "image"
        await wait("the page is listed") { !page.assets.isEmpty }
        let tab = BrowseState(appContext: page.appContext, scope: .everyLibrary)

        await tab.search(for: "cards", filteredLike: page)
        XCTAssertEqual(server.asked.last?.filters, ["media:image", "query:cards"])
        XCTAssertEqual(tab.mode, .search)

        // Without words, the filters alone.
        await tab.search(for: "", filteredLike: page)
        await wait("listed") { !tab.assets.isEmpty }
        XCTAssertEqual(server.asked.last?.filters, ["media:image"])
        XCTAssertEqual(tab.mode, .library)
    }

    // MARK: - Several libraries together

    func testSeveralLibrariesAreListedAndSearchedTogether() async {
        server.answer = { _ in ([("a", "2024-06-04")], nil) }
        let state = state(.librariesTogether)
        state.list(only: nil)
        await wait("listed") { !state.assets.isEmpty }
        XCTAssertEqual(server.asked.map(\.filters), [[]], "every library's, with nothing chosen")
        XCTAssertEqual(state.assets.first?.libraryName, "One")

        await state.search(for: "cards")
        XCTAssertEqual(server.asked.last?.filters, ["query:cards"])
    }

    func testALibraryLeftOutIsNeitherListedNorSearched() async {
        server.answer = { _ in ([("a", "2024-06-04")], nil) }
        let state = state(.librariesTogether)
        state.filters.mediaType = "video"
        state.list(only: ["l1", "l3"])
        await wait("listed") { !state.assets.isEmpty }
        XCTAssertEqual(server.asked.last?.filters, ["library:l1,l3", "media:video"])

        await state.search(for: "cards")
        XCTAssertEqual(server.asked.last?.filters, ["library:l1,l3", "media:video", "query:cards"])
        // Left out while a search is on: the search is asked for again.
        state.toggleSelection(assetId: "a")
        state.list(only: ["l1"])
        await wait("searched again") {
            server.asked.last?.filters == ["library:l1", "media:video", "query:cards"] && !state.isSearching
        }
        XCTAssertFalse(state.isSelecting, "what was chosen may not be here any more")
        await state.refreshCurrent()
        XCTAssertEqual(server.asked.last?.filters, ["library:l1", "media:video"])
    }

    func testDaysOfAnEarlierYearLeaveOutWhatHasNoDateOfItsOwn() async {
        server.answer = { asked in
            asked.after == nil ? ([("a", "2019-12-24"), ("b", "2019-12-20")], "c1") : ([("c", "2019-12-19"), ("d", "")], "c2")
        }
        let state = state(.librariesTogether)
        state.leavesOutUndated = true
        var days = BrowseFilter()
        (days.dateFrom, days.dateTo) = ("2019-12-19", "2019-12-24")
        state.list(only: ["l1"], filters: days)
        await wait("listed") { state.assets.count == 2 }
        XCTAssertEqual(server.asked.map(\.filters), [["library:l1", "date:2019-12-19,2019-12-24"]])
        await state.loadNextPage()
        XCTAssertEqual(state.assets.map(\.assetId), ["a", "b", "c"])
        XCTAssertFalse(state.hasMoreAssets, "nothing with a date follows")
    }

    func testClearingWordsAndFiltersListsTheLibraryAgain() async {
        server.answer = { _ in ([("a", "2024-06-04")], nil) }
        let state = state(.openLibrary, library: "l1")
        state.filters.mediaType = "video"
        await state.search(for: "cards")
        state.clearSearchAndFilters()
        await wait("listed") { !state.assets.isEmpty }
        XCTAssertEqual(server.asked.last?.filters, ["library:l1"])
        XCTAssertFalse(state.filters.hasActiveFilters)
        XCTAssertEqual(state.wordsSearched, "")
    }

    // MARK: - A filter picked while the photos are loading

    func testAFilterPickedWhileLoadingIsTheOneShown() async {
        server.answer = { asked in
            if asked.filters.contains("media:video") { return ([("video", "2024-06-04")], nil) }
            Thread.sleep(forTimeInterval: 0.2) // everything, slowly
            return ([("photo", "2024-06-04")], nil)
        }
        let state = state(.openLibrary, library: "l1")
        let first = Task { await state.loadNextPage() }
        await wait("the first is under way") { state.isLoadingAssets }
        state.filters.mediaType = "video"
        await wait("the second came") { !state.assets.isEmpty }
        await first.value
        try? await Task.sleep(for: .milliseconds(300))
        XCTAssertEqual(state.assets.map(\.assetId), ["video"])
        XCTAssertFalse(state.isLoadingAssets)
    }

    // MARK: - Days

    func testTheDayTheListEndsInIsntWholeUntilMoreIsListed() async {
        server.answer = { asked in
            asked.after == nil
                ? ([("a", "2024-06-05"), ("b", "2024-06-04")], "more")
                : ([("c", "2024-06-04")], nil)
        }
        let state = state(.openLibrary, library: "l1")
        await state.loadNextPage()
        XCTAssertEqual(state.assets.count, 2, "a day isn't loaded whole before it's asked for")
        XCTAssertEqual(state.dayStillLoading, "2024-06-04")
        await state.loadNextPage()
        XCTAssertNil(state.dayStillLoading)
    }

    func testChoosingADayListsAndChoosesTheRestOfIt() async {
        server.answer = { asked in
            switch asked.after {
            case nil: return ([("a", "2024-06-05"), ("b", "2024-06-04")], "2")
            case "2": return ([("c", "2024-06-04")], "3")
            default: return ([("d", "2024-06-04"), ("e", "2024-06-03")], "4")
            }
        }
        let state = state(.openLibrary, library: "l1")
        await state.loadNextPage()
        state.selectGroup(["b"], dateISO: "2024-06-04")
        await wait("the rest is chosen") { state.selectedAssetIds == ["b", "c", "d"] && !state.isCompletingSelection }
        XCTAssertEqual(server.asked.map(\.limit), ["100", "500", "500"])
        XCTAssertEqual(state.dayStillLoading, "2024-06-03", "no more than that day")
        XCTAssertNil(state.notice)
    }

    func testADayWhoseRestDoesntLoadSaysSo() async {
        server.answer = { asked in asked.after == nil ? ([("b", "2024-06-04")], "2") : nil }
        let state = state(.openLibrary, library: "l1")
        await state.loadNextPage()
        state.selectGroup(["b"], dateISO: "2024-06-04")
        await wait("it says so") { state.notice != nil && !state.isCompletingSelection }
        XCTAssertEqual(state.notice?.isProblem, true)
        XCTAssertEqual(state.selectedAssetIds, ["b"])
    }

    func testChoosingAPartOfADayOneByOneLeavesTheDayToChoose() async {
        server.answer = { asked in asked.after == nil ? ([("b", "2024-06-04")], "2") : ([("c", "2024-06-04")], nil) }
        let state = state(.openLibrary, library: "l1")
        await state.loadNextPage()
        state.toggleSelection(assetId: "b")
        state.selectGroup(["b"], dateISO: "2024-06-04")
        await wait("the rest is chosen") { state.selectedAssetIds == ["b", "c"] && !state.isCompletingSelection }
    }

    func testChoosingThoseWithNoDateChoosesTheRestOfThem() async {
        server.answer = { asked in asked.after == nil ? ([("a", "2024-06-04"), ("b", "")], "2") : ([("c", "")], nil) }
        let state = state(.openLibrary, library: "l1")
        await state.loadNextPage()
        XCTAssertEqual(state.dayStillLoading, "")
        state.selectGroup(["b"], dateISO: "")
        await wait("the rest is chosen") { state.selectedAssetIds == ["b", "c"] && !state.isCompletingSelection }
    }

    // MARK: - Jumping to a day

    func testAListLongerThanAPageHasAHandleForItsDays() async {
        server.days = [("2024-06-04", 2), ("2019-12-24", 1)]
        server.answer = { asked in
            if asked.filters.contains("media:video") { return ([("v", "2024-06-04")], nil) }
            return asked.after == nil ? ([("a", "2024-06-04")], "2") : ([("b", "2024-06-04"), ("c", "2019-12-24")], nil)
        }
        let state = state(.openLibrary, library: "l1")
        await state.loadNextPage()
        await state.loadRail()
        XCTAssertEqual(server.askedForDays, [["library:l1"]])
        XCTAssertEqual(state.rail?.years.map(\.year), ["2024", "2019"])

        // Asked again when the list is, though all of it had come.
        await state.loadNextPage()
        await state.refreshCurrent()
        await state.loadRail()
        XCTAssertEqual(server.askedForDays.count, 2)

        // One page has none, nor has a list in another order.
        state.filters.mediaType = "video"
        XCTAssertNil(state.rail)
        await wait("the videos are listed") { state.assets.map(\.assetId) == ["v"] }
        await state.loadRail()
        state.filters = BrowseFilter()
        state.filters.sortField = "file_size"
        await wait("the largest are listed") { state.assets.map(\.assetId) == ["a"] }
        await state.loadRail()
        XCTAssertEqual(server.askedForDays.count, 2)
        XCTAssertNil(state.rail)
    }

    func testListingOnGoesNoFurtherThanWanted() async {
        server.answer = { asked in
            let page = Int(asked.after ?? "0")!
            return ([("p\(page)", "20\(24 - page)-06-04")], page < 9 ? "\(page + 1)" : nil)
        }
        let state = state(.openLibrary, library: "l1")
        await state.loadNextPage()
        XCTAssertTrue(state.hasListed("2024-06-05"))
        XCTAssertFalse(state.hasListed("2024-06-04"), "more of it may come")
        await state.listOn { !state.hasListed("2022-06-04") }
        XCTAssertEqual(state.assets.count, 4)
        XCTAssertEqual(server.asked.dropFirst().map(\.limit), ["500", "500", "500"])
        await state.listOn { true }
        XCTAssertEqual(state.assets.count, 10)
        XCTAssertTrue(state.hasListed("2015-06-04"))
    }

    func testListingOnStopsWhenAPageDoesntCome() async {
        server.answer = { asked in asked.after == nil ? ([("a", "2024-06-04")], "2") : nil }
        let state = state(.openLibrary, library: "l1")
        await state.loadNextPage()
        await state.listOn { true }
        XCTAssertEqual(server.asked.count, 2)
        XCTAssertFalse(state.hasListed("2019-01-01"))
    }

    // MARK: - A project's day

    /// The library's own list may end in the same day: it's left as it is.
    func testChoosingAProjectsDayAsksForAllOfItInThatProject() async {
        server.answer = { asked in
            if !asked.filters.contains("project:p1") { return ([("mine", "2024-06-04")], "more") }
            return asked.after == nil
                ? ([("b", "2024-06-04"), ("c", "2024-06-04")], "2")
                : ([("d", "2024-06-04"), ("undated", "2024-06-05")], nil)
        }
        let state = state(.openLibrary, library: "l1")
        await state.loadNextPage()
        XCTAssertEqual(state.dayStillLoading, "2024-06-04")
        let project = LeafFilter(type: "project", value: "p1")

        state.selectDay(["b"], day: "2024-06-04", isWhole: false, of: project)
        await wait("the rest is chosen") { state.selectedAssetIds == ["b", "c", "d"] && !state.isCompletingSelection }
        XCTAssertEqual(state.assets.map(\.assetId), ["mine"])
        XCTAssertEqual(server.asked.last?.filters, ["project:p1", "date:2024-06-04,2024-06-04"])
        XCTAssertTrue(state.hasChosen(["b"], day: "2024-06-04", isWhole: false))

        state.selectDay(["b"], day: "2024-06-04", isWhole: false, of: project)
        XCTAssertTrue(state.selectedAssetIds.isEmpty, "letting go of the day lets go of the rest too")
        XCTAssertFalse(state.isSelecting)
    }

    func testTwoDaysChosenTogetherAreBothWhole() async {
        server.answer = { asked in
            asked.filters.contains("date:2024-06-04,2024-06-04")
                ? ([("a", "2024-06-04"), ("b", "2024-06-04")], nil)
                : ([("c", "2024-06-03"), ("d", "2024-06-03")], nil)
        }
        let state = state(.openLibrary)
        let person = LeafFilter(type: "person", value: "p1")
        state.selectDay(["a"], day: "2024-06-04", isWhole: false, of: person)
        state.selectDay(["c"], day: "2024-06-03", isWhole: false, of: person)
        await wait("both are chosen") { state.selectedAssetIds == ["a", "b", "c", "d"] && !state.isCompletingSelection }
    }

    func testAProjectsDayWhoseRestDoesntLoadSaysSoAndCanBeChosenAgain() async {
        server.answer = { _ in nil }
        let state = state(.openLibrary)
        let project = LeafFilter(type: "project", value: "p1")
        state.selectDay(["a"], day: "2024-06-04", isWhole: false, of: project)
        await wait("it says so") { state.notice != nil && !state.isCompletingSelection }
        XCTAssertEqual(state.selectedAssetIds, ["a"])
        XCTAssertFalse(state.hasChosen(["a"], day: "2024-06-04", isWhole: false))

        server.answer = { _ in ([("a", "2024-06-04"), ("b", "2024-06-04")], nil) }
        state.selectDay(["a"], day: "2024-06-04", isWhole: false, of: project)
        await wait("now it's whole") { state.selectedAssetIds == ["a", "b"] }
    }

    func testSelectPhotosStartsWithNoneAndAnotherLibraryClearsThem() async {
        server.answer = { _ in ([("a", "2024-06-04")], nil) }
        let state = state(.openLibrary, library: "l1")
        state.startSelecting()
        XCTAssertTrue(state.isSelecting)
        XCTAssertTrue(state.selectedAssetIds.isEmpty)
        state.toggleSelection(assetId: "a")
        XCTAssertEqual(state.selectedAssetIds, ["a"])
        state.selectedLibraryId = "l2"
        state.handleSelectedLibraryChange()
        XCTAssertFalse(state.isSelecting)
        XCTAssertTrue(state.selectedAssetIds.isEmpty)
    }

    // MARK: - Dates

    func testTheDatesOffered() {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "America/New_York")!
        calendar.firstWeekday = 1
        // Saturday 26 December 2026, late in the evening in New York.
        let now = ISO8601DateFormatter().date(from: "2026-12-27T03:00:00Z")!
        let days = DateChoice.allCases.map { choice -> [String] in
            let (from, to) = choice.days(now: now, calendar: calendar)
            return [from, to]
        }
        XCTAssertEqual(days, [
            ["2026-12-26", "2026-12-26"], ["2026-12-20", "2026-12-26"], ["2026-12-01", "2026-12-26"],
            ["2026-01-01", "2026-12-26"], ["2025-01-01", "2025-12-31"],
        ])
    }

    func testTheDatesAsAPersonSaysThem() {
        var filter = BrowseFilter()
        XCTAssertNil(filter.datesSaid)
        filter.dateFrom = "2024-06-01"
        filter.dateTo = "2024-06-01"
        XCTAssertEqual(filter.datesSaid?.contains("2024"), true)
        XCTAssertEqual(filter.datesSaid?.contains("–"), false, "one day is one day")
        filter.dateTo = "2024-06-04"
        XCTAssertEqual(filter.datesSaid?.contains("–"), true)
    }

    // MARK: - Links

    func testLinksToALibrary() {
        let server = URL(string: "https://photos.example")!
        XCTAssertEqual(ClipLink.library(server: server, libraryId: "l1").absoluteString,
                       "https://photos.example/libraries/l1/browse")
        XCTAssertEqual(ClipLink.librarySettings(server: server, libraryId: "l1").absoluteString,
                       "https://photos.example/libraries/l1/settings")
    }

    /// As the web app writes them (useBrowseAddress.ts), so it lists the same.
    func testTheLinkToWhatsListedKeepsTheWordsFiltersFolderAndOrder() async throws {
        server.answer = { _ in ([("a", "2024-06-04")], nil) }
        let state = state(.openLibrary, library: "l1")
        XCTAssertEqual(state.linkToList?.absoluteString, "https://photos.example/libraries/l1/browse")
        state.selectedPath = "Trips/A & B"
        state.filters.mediaType = "video"
        state.filters.isoMin = 400
        state.filters.dateFrom = "2024-06-01"
        state.filters.dateTo = "2024-06-04"
        state.filters.sortDirection = "asc"
        await state.search(for: "red car")
        let link = try XCTUnwrap(state.linkToList)
        XCTAssertFalse(link.absoluteString.contains("+"), "a space to a web page")
        let parts = try XCTUnwrap(URLComponents(url: link, resolvingAgainstBaseURL: false))
        XCTAssertEqual(parts.path, "/libraries/l1/browse")
        XCTAssertEqual(parts.queryItems?.map { "\($0.name)=\($0.value ?? "")" }, [
            "path=Trips/A & B", "f=query:red car", "f=media:video", "f=iso:400+", "f=date:2024-06-01,2024-06-04",
            "dir=asc"])
        XCTAssertTrue(link.absoluteString.contains("A%20%26%20B"))
        XCTAssertNil(self.state(.everyLibrary).linkToList, "no library, no page of its own")
    }

    func testFiltersByRatingAreEachPersonsOwn() {
        var filter = BrowseFilter()
        filter.mediaType = "image"
        XCTAssertFalse(filter.goesByRatings)
        filter.starMin = 4
        XCTAssertTrue(filter.goesByRatings)
    }

    func testWhatsSelectedIsNamedAfterItsDays() async throws {
        server.answer = { _ in ([("a", "2026-12-19"), ("b", "2026-12-20"), ("c", "2026-12-21")], nil) }
        let state = state(.openLibrary, library: "l1")
        await state.loadNextPage()
        XCTAssertNil(state.daysOfSelected)
        state.toggleSelection(assetId: "a")
        var days = BrowseFilter()
        (days.dateFrom, days.dateTo) = ("2026-12-19", "2026-12-19")
        XCTAssertEqual(state.daysOfSelected, days.datesSaid)
        state.toggleSelection(assetId: "c")
        days.dateTo = "2026-12-21"
        XCTAssertEqual(state.daysOfSelected, days.datesSaid)
        XCTAssertNotNil(days.datesSaid)

        let project = [("c", "2025-07-04T10:00:00"), ("x", "2025-07-09T10:00:00")]
        days.dateFrom = "2025-07-04"
        days.dateTo = "2025-07-04"
        XCTAssertEqual(state.daysOfSelected(in: project, id: \.0, takenAt: \.1), days.datesSaid, "a page's own list")
    }

    func testAVideosLength() {
        XCTAssertEqual([0, 34.6, 725, 3723, -1, .nan].map(clipLength),
                       ["0:00", "0:34", "12:05", "1:02:03", "0:00", "0:00"])
    }
}
