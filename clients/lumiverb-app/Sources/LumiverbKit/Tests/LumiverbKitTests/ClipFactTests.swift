import XCTest
@testable import LumiverbKit

/// A clip's details as things a list can be narrowed to (`ClipFact`), and
/// what a tap on one in the viewer does (`BrowseState.narrowFromViewer`).
@MainActor
final class ClipFactTests: XCTestCase {

    private class StubAppContext: BrowseAppContext {
        var client: APIClient? = nil
        var libraries: [Library] = []
        var embeddingModelId: String = ""
        var embeddingModelVersion: String = ""
    }

    private func detail(_ more: [String: Any] = [:]) throws -> AssetDetail {
        var json: [String: Any] = [
            "asset_id": "a1", "library_id": "l1", "rel_path": "2026/a1.jpg",
            "media_type": "image", "status": "described",
        ]
        json.merge(more) { _, new in new }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(AssetDetail.self, from: JSONSerialization.data(withJSONObject: json))
    }

    private func narrowed(by fact: ClipFact) -> BrowseFilter {
        var filter = BrowseFilter()
        fact.narrow(&filter)
        return filter
    }

    // MARK: - The list

    func testWhatTheCameraRecordedInTheOrderItIsSaid() throws {
        let facts = try detail([
            "camera_make": "Canon", "camera_model": "EOS R5", "lens_model": "RF 35mm F1.8",
            "exposure_time_us": 8000, "aperture": 2.8, "iso": 320,
            "focal_length": 35.0, "focal_length_35mm": 56.0,
        ]).cameraFacts

        XCTAssertEqual(facts.map(\.kind), [.camera, .lens, .exposure, .aperture, .iso, .focalLength])
        XCTAssertEqual(facts.map(\.value), ["Canon EOS R5", "RF 35mm F1.8", "1/125s", "f/2.8", "320", "35mm (56mm eq)"])
        // With no heading over it, a bare number says nothing.
        XCTAssertEqual(facts.first { $0.kind == .iso }?.alone, "ISO 320")
        XCTAssertEqual(facts.first { $0.kind == .aperture }?.alone, "f/2.8")
    }

    func testEachNarrowsToItsOwnValueAndNothingElse() throws {
        let facts = try detail([
            "camera_make": "Canon", "camera_model": "EOS R5", "lens_model": "RF 35mm F1.8",
            "exposure_time_us": 8000, "aperture": 2.8, "iso": 320, "focal_length": 35.0,
        ]).cameraFacts
        func fact(_ kind: ClipFact.Kind) throws -> ClipFact { try XCTUnwrap(facts.first { $0.kind == kind }) }

        var camera = BrowseFilter()
        camera.cameraMake = "Canon"
        camera.cameraModel = "EOS R5"
        XCTAssertEqual(narrowed(by: try fact(.camera)), camera)

        var lens = BrowseFilter()
        lens.lensModel = "RF 35mm F1.8"
        XCTAssertEqual(narrowed(by: try fact(.lens)), lens)

        var exposure = BrowseFilter()
        exposure.exposureMinUs = 8000
        exposure.exposureMaxUs = 8000
        XCTAssertEqual(narrowed(by: try fact(.exposure)), exposure)

        var aperture = BrowseFilter()
        aperture.apertureMin = 2.8
        aperture.apertureMax = 2.8
        XCTAssertEqual(narrowed(by: try fact(.aperture)), aperture)

        var iso = BrowseFilter()
        iso.isoMin = 320
        iso.isoMax = 320
        XCTAssertEqual(narrowed(by: try fact(.iso)), iso)

        var focal = BrowseFilter()
        focal.focalLengthMin = 35
        focal.focalLengthMax = 35
        XCTAssertEqual(narrowed(by: try fact(.focalLength)), focal)
    }

    /// A lens with no contacts: the camera writes an aperture of 0, a focal
    /// length of 0 and dashes for the lens. They are shown as the file has
    /// them, and narrow to the other clips that read the same.
    func testValuesAreShownAsTheFileHasThem() throws {
        let facts = try detail([
            "camera_make": "Canon", "camera_model": "EOS R5", "lens_model": "----",
            "exposure_time_us": 8000, "aperture": 0.0, "iso": 320,
            "focal_length": 0.0, "focal_length_35mm": 0.0,
        ]).cameraFacts

        XCTAssertEqual(facts.map(\.kind), [.camera, .lens, .exposure, .aperture, .iso, .focalLength])
        XCTAssertEqual(facts.map(\.value), ["Canon EOS R5", "----", "1/125s", "f/0.0", "320", "0mm"])

        var lens = BrowseFilter()
        lens.lensModel = "----"
        XCTAssertEqual(narrowed(by: facts[1]), lens)
        var aperture = BrowseFilter()
        aperture.apertureMin = 0
        aperture.apertureMax = 0
        XCTAssertEqual(narrowed(by: facts[3]), aperture)
    }

    /// The 35mm figure is the camera's own, from the file. Where the file
    /// has none, the app works none out.
    func testA35mmFigureIsShownOnlyWhereTheFileHasOne() throws {
        XCTAssertEqual(try detail(["focal_length": 35.0]).cameraFacts.map(\.value), ["35mm"])
        XCTAssertEqual(
            try detail(["focal_length": 35.0, "focal_length_35mm": 56.0]).cameraFacts.map(\.value),
            ["35mm (56mm eq)"])
        // Full frame: the same number twice says nothing more.
        XCTAssertEqual(
            try detail(["focal_length": 35.0, "focal_length_35mm": 35.0]).cameraFacts.map(\.value),
            ["35mm"])
        // It narrows by the focal length the lens was at, whichever is shown.
        var focal = BrowseFilter()
        focal.focalLengthMin = 35
        focal.focalLengthMax = 35
        let fact = try XCTUnwrap(try detail(["focal_length": 35.0, "focal_length_35mm": 56.0]).cameraFacts.first)
        XCTAssertEqual(narrowed(by: fact), focal)
    }

    /// The chip of a filter reads as the row that made it.
    func testTheChipOfAShutterSpeedSaysTheSpeed() throws {
        let fact = try XCTUnwrap(try detail(["exposure_time_us": 8000]).cameraFacts.first)
        XCTAssertEqual(narrowed(by: fact).activeFilters.map(\.label), [fact.value])

        var range = BrowseFilter()
        range.exposureMinUs = 4000
        range.exposureMaxUs = 8000
        XCTAssertEqual(range.activeFilters.map(\.label), ["Exposure"])
    }

    func testNothingRecordedIsNoFacts() throws {
        XCTAssertTrue(try detail().cameraFacts.isEmpty)
        XCTAssertNil(try detail().dayFact)
    }

    func testTheDayItWasTakenNarrowsToThatDay() throws {
        let day = try XCTUnwrap(try detail(["taken_at": "2026-12-28T15:14:00+00:00"]).dayFact)
        var expected = BrowseFilter()
        expected.dateFrom = "2026-12-28"
        expected.dateTo = "2026-12-28"
        XCTAssertEqual(narrowed(by: day), expected)
    }

    func testATagNarrowsToThatTag() {
        var expected = BrowseFilter()
        expected.tag = "dolphin"
        XCTAssertEqual(narrowed(by: .tag("dolphin")), expected)
        // Two tags are two rows of a list.
        XCTAssertNotEqual(ClipFact.tag("dolphin").id, ClipFact.tag("fin").id)
    }

    // MARK: - Tapped in the viewer

    /// Searched for a word, opened a result, tapped its aperture: the word,
    /// the filter that was on, and the aperture.
    func testADetailTappedOverASearchNarrowsThatSearch() throws {
        let state = BrowseState(appContext: StubAppContext())
        state.filters.cameraMake = "Canon"
        state.committedSearchQuery = "dolphin"
        state.mode = .search
        state.selectedAssetId = "a1"
        let aperture = try XCTUnwrap(try detail(["aperture": 2.8]).cameraFacts.first)

        let elsewhere = state.narrowFromViewer(aperture.narrow)

        XCTAssertNil(elsewhere, "narrowed here")
        XCTAssertNil(state.selectedAssetId, "the viewer closed")
        XCTAssertEqual(state.committedSearchQuery, "dolphin")
        XCTAssertEqual(state.mode, .search)
        XCTAssertEqual(state.filters.cameraMake, "Canon")
        XCTAssertEqual(state.filters.apertureMin, 2.8)
        XCTAssertEqual(state.filters.apertureMax, 2.8)

        // And a tag on top of those.
        state.selectedAssetId = "a2"
        XCTAssertNil(state.narrowFromViewer(ClipFact.tag("fin").narrow))
        XCTAssertEqual(state.filters.tag, "fin")
        XCTAssertEqual(state.filters.apertureMin, 2.8)
        XCTAssertEqual(state.committedSearchQuery, "dolphin")
    }

    /// A person's page is no search. A detail tapped over its photos gives
    /// the filters for one: that person and the detail. The library's own
    /// page, behind, keeps its filters.
    func testADetailTappedOverAPersonsPhotosIsASearchForThatPersonAndTheDetail() throws {
        let state = BrowseState(appContext: StubAppContext())
        state.filters.cameraMake = "Canon"
        var person = BrowseFilter()
        person.personId = "p1"
        person.personDisplayName = "Ada"
        state.displayedAssetIdsOverride = ["a1", "a2"]
        state.overrideAsFilter = person
        state.selectedAssetId = "a1"
        let iso = try XCTUnwrap(try detail(["iso": 320]).cameraFacts.first)

        let elsewhere = try XCTUnwrap(state.narrowFromViewer(iso.narrow))

        XCTAssertEqual(elsewhere.personId, "p1")
        XCTAssertEqual(elsewhere.isoMin, 320)
        XCTAssertNil(elsewhere.cameraMake, "not the library page's filters")
        XCTAssertNil(state.selectedAssetId, "the viewer closed")
        XCTAssertNil(state.displayedAssetIdsOverride)
        XCTAssertNil(state.overrideAsFilter)
        var untouched = BrowseFilter()
        untouched.cameraMake = "Canon"
        XCTAssertEqual(state.filters, untouched)
    }

    /// A project's page has nothing that would list it in a search: the
    /// detail alone.
    func testADetailTappedOverAProjectsPhotosIsASearchForTheDetail() throws {
        let state = BrowseState(appContext: StubAppContext())
        state.displayedAssetIdsOverride = ["a1"]
        state.selectedAssetId = "a1"

        let elsewhere = try XCTUnwrap(state.narrowFromViewer(ClipFact.tag("dolphin").narrow))

        var expected = BrowseFilter()
        expected.tag = "dolphin"
        XCTAssertEqual(elsewhere, expected)
    }

    func testASearchBegunFromElsewhereTakesThePlaceOfTheOneThatWasThere() {
        let state = BrowseState(appContext: StubAppContext())
        state.filters.tag = "boat"
        state.committedSearchQuery = "harbor"
        state.mode = .search
        var wanted = BrowseFilter()
        wanted.personId = "p1"
        wanted.isoMin = 320
        wanted.isoMax = 320

        state.show(filteredBy: wanted)

        XCTAssertEqual(state.filters, wanted)
        XCTAssertEqual(state.committedSearchQuery, "")
        XCTAssertEqual(state.mode, .library)
    }
}
