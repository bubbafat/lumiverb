import AVKit
import XCTest
@testable import LumiverbKit

@MainActor
final class CaptionsTests: XCTestCase {
    private struct Case: Decodable {
        struct Shown: Decodable {
            let from: Double
            let to: Double
            let lines: [String]
        }
        let name: String
        let srt: String
        let captions: [Shown]
    }

    /// The web page's own cases: a transcript is the same captions in both.
    func testATranscriptIsTheSameCaptionsAsOnTheWeb() throws {
        var repo = URL(fileURLWithPath: #filePath)
        for _ in 0..<7 { repo.deleteLastPathComponent() }
        let file = repo.appendingPathComponent("src/ui/web/src/lib/captions.cases.json")
        let cases = try JSONDecoder().decode([Case].self, from: Data(contentsOf: file))
        XCTAssertGreaterThan(cases.count, 8)
        for one in cases {
            let made = Captions.of(one.srt)
            XCTAssertEqual(made.map(\.lines), one.captions.map(\.lines), one.name)
            for (a, b) in zip(made, one.captions) {
                XCTAssertEqual(a.from, b.from, accuracy: 0.0005, one.name)
                XCTAssertEqual(a.to, b.to, accuracy: 0.0005, one.name)
            }
        }
    }

    func testNoTranscriptIsNoCaptions() {
        XCTAssertEqual(Captions.of(nil), [])
    }

    func testTheCaptionAtAMoment() {
        let captions = [Caption(from: 1, to: 3, lines: ["a"]), Caption(from: 2.5, to: 4, lines: ["b"])]
        XCTAssertNil(Captions.at(0.9, in: captions))
        XCTAssertEqual(Captions.at(1, in: captions)?.lines, ["a"])
        XCTAssertEqual(Captions.at(2.7, in: captions)?.lines, ["b"], "the later of two")
        XCTAssertNil(Captions.at(4, in: captions))
    }

    private func viewModel() throws -> VideoPlayerViewModel {
        guard let url = Bundle.module.url(
            forResource: "transcribe-english-brownfox-480.mov", withExtension: nil, subdirectory: "Fixtures"
        ) else { throw XCTSkip("fixture missing") }
        let vm = VideoPlayerViewModel()
        vm.player = AVPlayer(url: url)
        vm.source = .local
        vm.captions.captions = [Caption(from: 0, to: 1, lines: ["first"]), Caption(from: 1, to: 2, lines: ["second"])]
        return vm
    }

    private func shown(_ vm: VideoPlayerViewModel, _ lines: [String]) async throws {
        for _ in 0..<80 where vm.captions.lines != lines { try await Task.sleep(for: .milliseconds(25)) }
        XCTAssertEqual(vm.captions.lines, lines)
    }

    func testCaptionsFollowTheVideoWhileTheyAreOn() async throws {
        let vm = try viewModel()
        await vm.seek(VideoStart(assetId: "a", seconds: 0.5))
        XCTAssertEqual(vm.captions.lines, [], "off until turned on")
        vm.captions.isOn = true
        XCTAssertEqual(vm.captions.lines, ["first"], "at once, playing or not")
        await vm.seek(VideoStart(assetId: "a", seconds: 1.5))
        try await shown(vm, ["second"])
        vm.captions.isOn = false
        XCTAssertEqual(vm.captions.lines, [])
        vm.tearDown()
    }

    func testAnotherTranscriptOrNoVideoLeavesNoOldWords() async throws {
        let vm = try viewModel()
        vm.captions.isOn = true
        await vm.seek(VideoStart(assetId: "a", seconds: 0.5))
        try await shown(vm, ["first"])
        vm.captions.captions = [Caption(from: 0, to: 1, lines: ["corrected"])]
        XCTAssertEqual(vm.captions.lines, ["corrected"])
        vm.tearDown()
        XCTAssertEqual(vm.captions.lines, [])
    }

    func testTheyStandAtTheFootOfThePictureClearOfTheControls() {
        let phone = CGSize(width: 400, height: 800)
        let wide = CaptionsView.picture(CGSize(width: 1920, height: 1080), in: phone)
        XCTAssertEqual(CaptionsView.foot(of: wide, in: phone), 287.5 + 11.25, "in the picture, not the black under it")
        let tall = CaptionsView.picture(CGSize(width: 1000, height: 2000), in: phone)
        XCTAssertEqual(CaptionsView.foot(of: tall, in: phone), CaptionsView.controls)
        let small = CGSize(width: 300, height: 150)
        XCTAssertEqual(CaptionsView.foot(of: CGRect(origin: .zero, size: small), in: small), 50, "never far up a small one")
        XCTAssertEqual(CaptionsView.picture(CGSize(width: 1920, height: 1080), in: phone),
                       CGRect(x: 0, y: 287.5, width: 400, height: 225))
        XCTAssertEqual(CaptionsView.picture(CGSize(width: 1000, height: 2000), in: phone),
                       CGRect(x: 0, y: 0, width: 400, height: 800))
        XCTAssertEqual(CaptionsView.picture(nil, in: phone), CGRect(origin: .zero, size: phone), "not known yet")
    }
}
