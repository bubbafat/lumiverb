import AVKit
import SwiftUI

/// Shows what's said over every video that has a transcript. For every
/// video, and remembered on this device; off until it's turned on.
public struct CaptionsButton: View {
    /// Named as the web page's.
    static let key = "lv_captions"
    @AppStorage(Self.key) private var isOn = false

    public init() {}

    public var body: some View {
        Button { isOn.toggle() } label: {
            Image(systemName: isOn ? "captions.bubble.fill" : "captions.bubble")
                .finger()
        }
        .accessibilityLabel("Captions")
        .accessibilityValue(isOn ? "On" : "Off")
        .help("Show what's said over the video")
    }
}

/// The caption for the moment a player is at. AVPlayer shows only captions
/// that are in the video's own file, so the player's overlay draws these.
@MainActor
final class CaptionsOnScreen: ObservableObject {
    @Published private(set) var lines: [String] = []

    var captions: [Caption] = [] { didSet { watch() } }
    var isOn = false { didSet { if isOn != oldValue { watch() } } }
    var player: AVPlayer? { didSet { if player !== oldValue { watch() } } }

    private var watching: Watch?

    /// Told of the time while there's something to show, and when it jumps.
    private func watch() {
        watching = nil
        guard isOn, !captions.isEmpty, let player else { return show(nil) }
        show(player.currentTime())
        watching = Watch(player) { [weak self] time in self?.show(time) }
    }

    private func show(_ time: CMTime?) {
        let now = time.flatMap { Captions.at($0.seconds, in: captions)?.lines } ?? []
        if now != lines { lines = now }
    }

    /// A player must be told to stop before it goes: this does it on the way out.
    private final class Watch {
        private let player: AVPlayer
        private let token: Any

        init(_ player: AVPlayer, tell: @escaping @MainActor @Sendable (CMTime) -> Void) {
            self.player = player
            token = player.addPeriodicTimeObserver(
                forInterval: CMTime(value: 1, timescale: 10), queue: .main
            ) { time in MainActor.assumeIsolated { tell(time) } }
        }

        deinit { player.removeTimeObserver(token) }
    }
}

/// The captions, at the foot of the picture (not of the black around it).
struct CaptionsView: View {
    @ObservedObject var captions: CaptionsOnScreen
    @ScaledMetric(relativeTo: .body) private var smallest: CGFloat = 16

    var body: some View {
        GeometryReader { room in
            if !captions.lines.isEmpty {
                let picture = Self.picture(captions.player?.currentItem?.presentationSize, in: room.size)
                let size = max(smallest, min(picture.height * 0.045, picture.width * 0.042))
                words
                    .font(.system(size: size, weight: .medium))
                    .foregroundStyle(.white)
                    .multilineTextAlignment(.center)
                    .padding(.horizontal, size * 0.5)
                    .padding(.vertical, size * 0.25)
                    .background(.black.opacity(0.72), in: RoundedRectangle(cornerRadius: size * 0.25))
                    .padding(.horizontal, 8)
                    .padding(.bottom, Self.foot(of: picture, in: room.size))
                    .frame(width: room.size.width, height: room.size.height, alignment: .bottom)
            }
        }
        .allowsHitTesting(false)
        .accessibilityHidden(true)  // it's being said
    }

    /// Its lines, or where they're too wide (a narrow window, large text) the words as they fit.
    private var words: some View {
        ViewThatFits(in: .horizontal) {
            Text(captions.lines.joined(separator: "\n")).fixedSize(horizontal: true, vertical: false)
            Text(captions.lines.joined(separator: " "))
        }
    }

    /// The player's own controls, from the foot of its room up. It doesn't say when they show,
    /// so the captions stay above them, and don't jump.
    #if os(iOS)
    static let controls: CGFloat = 84
    #else
    static let controls: CGFloat = 110
    #endif

    /// How far up from the foot of the room they stand: just inside the picture, and clear of the controls.
    static func foot(of picture: CGRect, in room: CGSize) -> CGFloat {
        max(room.height - picture.maxY + max(8, picture.height * 0.05), min(controls, room.height / 3))
    }

    /// Where the player draws a video of this size: whole, in the middle.
    static func picture(_ video: CGSize?, in room: CGSize) -> CGRect {
        guard let video, video.width > 0, video.height > 0, room.width > 0, room.height > 0 else {
            return CGRect(origin: .zero, size: room)
        }
        let scale = min(room.width / video.width, room.height / video.height)
        let size = CGSize(width: video.width * scale, height: video.height * scale)
        return CGRect(x: (room.width - size.width) / 2, y: (room.height - size.height) / 2, width: size.width, height: size.height)
    }
}

// The player's own overlay, between its picture and its controls: it goes to full screen with them.
#if canImport(AppKit)
/// Clicks go to the player.
final class CaptionsOverlay: NSHostingView<CaptionsView> {
    override func hitTest(_ point: NSPoint) -> NSView? { nil }

    static func add(_ captions: CaptionsOnScreen, to player: AVPlayerView) {
        guard let overlay = player.contentOverlayView else { return }
        let view = CaptionsOverlay(rootView: CaptionsView(captions: captions))
        view.sizingOptions = []
        view.frame = overlay.bounds
        view.autoresizingMask = [.width, .height]
        overlay.addSubview(view)
    }
}
#elseif canImport(UIKit)
enum CaptionsOverlay {
    /// The caller keeps what's returned for as long as the player.
    @MainActor
    static func add(_ captions: CaptionsOnScreen, to player: AVPlayerViewController) -> UIViewController? {
        guard let overlay = player.contentOverlayView else { return nil }
        let host = UIHostingController(rootView: CaptionsView(captions: captions))
        host.safeAreaRegions = []
        host.view.backgroundColor = .clear
        host.view.isUserInteractionEnabled = false
        host.view.frame = overlay.bounds
        host.view.autoresizingMask = [.flexibleWidth, .flexibleHeight]
        overlay.addSubview(host.view)
        return host
    }
}
#endif
