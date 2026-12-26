import AVKit
import XCTest
@testable import LumiverbKit

@MainActor
final class LoopVideosTests: XCTestCase {
    private func player() throws -> AVPlayer {
        guard let url = Bundle.module.url(
            forResource: "transcribe-english-brownfox-480.mov", withExtension: nil, subdirectory: "Fixtures"
        ) else { throw XCTSkip("fixture missing") }
        return AVPlayer(url: url)
    }

    /// The view model with a video standing 1.5 seconds in, told that the video ended.
    private func ended(loops: Bool, item other: AVPlayerItem? = nil) async throws -> VideoPlayerViewModel {
        let vm = VideoPlayerViewModel()
        vm.loops = loops
        vm.player = try player()
        vm.source = .local
        await vm.seek(VideoStart(assetId: "a", seconds: 1.5))
        NotificationCenter.default.post(
            name: AVPlayerItem.didPlayToEndTimeNotification, object: other ?? vm.player?.currentItem
        )
        for _ in 0..<40 where vm.player!.currentTime().seconds > 0.05 {
            try await Task.sleep(for: .milliseconds(25))
        }
        return vm
    }

    func testAVideoThatEndsStartsAgainWhileLoopIsOn() async throws {
        let vm = try await ended(loops: true)
        XCTAssertEqual(vm.player!.currentTime().seconds, 0, accuracy: 0.05)
        XCTAssertEqual(vm.player!.actionAtItemEnd, .none)  // so it goes on playing
        vm.tearDown()
    }

    func testAVideoPlaysOnceOtherwise() async throws {
        let vm = try await ended(loops: false)
        XCTAssertEqual(vm.player!.currentTime().seconds, 1.5, accuracy: 0.05)
        XCTAssertEqual(vm.player!.actionAtItemEnd, .pause)
        vm.tearDown()
    }

    func testAnotherVideoEndingChangesNothingHere() async throws {
        let other = try player()
        let vm = try await ended(loops: true, item: other.currentItem)
        XCTAssertEqual(vm.player!.currentTime().seconds, 1.5, accuracy: 0.05)
        vm.tearDown()
    }

    func testLoopTurnedOnOnceAVideoHasEndedTakesItBackToItsStart() async throws {
        let vm = VideoPlayerViewModel()
        vm.player = try player()
        let player = vm.player!
        player.isMuted = true
        player.rate = 8
        for _ in 0..<400 where player.rate > 0 || player.currentTime() < (player.currentItem?.duration ?? .positiveInfinity) {
            try await Task.sleep(for: .milliseconds(25))
        }
        let end = player.currentTime().seconds
        XCTAssertGreaterThan(end, 1, "it played to its end")
        vm.loops = true
        for _ in 0..<40 where player.currentTime().seconds > 0.05 {
            try await Task.sleep(for: .milliseconds(25))
        }
        XCTAssertEqual(player.currentTime().seconds, 0, accuracy: 0.05)
        vm.tearDown()
    }

    func testLoopTurnedOnMidwayHoldsForThisVideoAndTheNext() async throws {
        let vm = VideoPlayerViewModel()
        vm.player = try player()
        XCTAssertEqual(vm.player!.actionAtItemEnd, .pause)
        vm.loops = true
        XCTAssertEqual(vm.player!.actionAtItemEnd, .none)
        vm.player = try player()
        XCTAssertEqual(vm.player!.actionAtItemEnd, .none)
        vm.loops = false
        XCTAssertEqual(vm.player!.actionAtItemEnd, .pause)
        vm.tearDown()
    }
}
