import XCTest
@testable import LumiverbKit

/// `Loaded`: "not known yet" is a state of its own, never "no" and never
/// "nothing".
final class LoadedTests: XCTestCase {

    func testNotKnownYetIsNotNothing() {
        var list = Loaded<String, [Int]>()
        XCTAssertFalse(list.isNone, "nothing asked yet isn't 'nothing here'")
        XCTAssertFalse(list.isWaiting)

        list.ask("a")
        XCTAssertTrue(list.isWaiting)
        XCTAssertFalse(list.isNone, "asked, and no answer yet")
        XCTAssertEqual(list.items, [])

        XCTAssertTrue(list.answer([], for: "a"))
        XCTAssertTrue(list.isNone, "the server said so")
        XCTAssertFalse(list.isWaiting)
    }

    func testTheLastAnswerIsDrawnUntilTheNextOneComes() {
        var clip = Loaded<String, String>()
        clip.ask("a")
        clip.answer("A", for: "a")

        clip.ask("b")
        XCTAssertNil(clip.value, "to act on: b's own, which isn't here")
        XCTAssertEqual(clip.shown, "A", "to draw: the bar keeps its shape")
        XCTAssertTrue(clip.isWaiting)

        clip.answer("B", for: "b")
        XCTAssertEqual(clip.shown, "B")

        // Two swipes with no answer between them.
        clip.ask("c")
        clip.ask("d")
        XCTAssertEqual(clip.shown, "B")
        XCTAssertEqual(clip.subject, "d")
    }

    func testAnAnswerAboutSomethingNoLongerAskedIsDropped() {
        var clip = Loaded<String, String>()
        clip.ask("a")
        clip.ask("b")
        XCTAssertFalse(clip.answer("A", for: "a"), "a slow one mustn't land on what's open now")
        XCTAssertNil(clip.value)
        XCTAssertFalse(clip.fail("no", for: "a"))
        XCTAssertNil(clip.problem)
        XCTAssertFalse(clip.change(for: "a") { $0 = "x" })
    }

    func testAnAnswerTheAppHasAlreadyMeansNoWait() {
        var clip = Loaded<String, String>()
        clip.ask("a")
        clip.answer("A", for: "a")
        clip.ask("b", known: "B, as fetched ahead")
        XCTAssertFalse(clip.isWaiting)
        XCTAssertEqual(clip.value, "B, as fetched ahead")
        // The fresh one replaces it.
        clip.answer("B", for: "b")
        XCTAssertEqual(clip.value, "B")
    }

    func testAskingAgainAboutTheSameThingKeepsItsAnswer() {
        var list = Loaded<String, [Int]>()
        list.ask("a")
        list.answer([1, 2], for: "a")
        list.fail("Couldn't load all of it.", for: "a")
        XCTAssertEqual(list.value, [1, 2], "what came stays, with the problem beside it")

        list.ask("a")
        XCTAssertEqual(list.value, [1, 2], "no blank while it loads again")
        XCTAssertNil(list.problem)
        XCTAssertFalse(list.isWaiting)
    }

    func testAnAskThatFailedDrawsNothingOfTheLastOne() {
        var clip = Loaded<String, String>()
        clip.ask("a")
        clip.answer("A", for: "a")
        clip.ask("b")
        XCTAssertTrue(clip.fail("Couldn't open it.", for: "b"))
        XCTAssertNil(clip.shown, "a's facts over b for good would be wrong: nothing is coming to replace them")
        XCTAssertFalse(clip.isWaiting)
        XCTAssertEqual(clip.problem, "Couldn't open it.")
    }

    func testAPageGoingAwayDoesNotEmptyTheNextOne() {
        var faces = Loaded<String, [Int]>()
        faces.ask("ada")
        faces.ask("bo")
        // Ada's page is told it has gone after Bo's came up.
        faces.leave("ada")
        XCTAssertEqual(faces.subject, "bo")
        XCTAssertTrue(faces.answer([1], for: "bo"))

        faces.leave("bo")
        XCTAssertNil(faces.subject)
        XCTAssertNil(faces.shown)
    }

    func testPagesOfAListAddUp() {
        var list = Loaded<TheList, [Int]>()
        list.ask(.whole)
        XCTAssertTrue(list.add([1, 2], for: .whole), "the first page is the answer")
        XCTAssertTrue(list.add([3], for: .whole))
        XCTAssertEqual(list.value, [1, 2, 3])
        XCTAssertTrue(list.change(for: .whole) { $0.removeAll { $0 == 2 } })
        XCTAssertEqual(list.items, [1, 3])
    }
}
