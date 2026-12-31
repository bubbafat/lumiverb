import AVKit
import Combine
import SwiftUI

/// Shows what's said over every video that has a transcript, for the
/// viewer's bar. An iPhone's is on the video itself (`CaptionsSwitch`).
public struct CaptionsButton: View {
    @AppStorage(CaptionsOnScreen.key) private var isOn = false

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
    /// On or off is for every video, and remembered on this device; off
    /// until it's turned on. Named as the web page's.
    static let key = "lv_captions"

    @Published private(set) var lines: [String] = []

    @Published var captions: [Caption] = [] { didSet { watch() } }
    @Published var isOn = false { didSet { if isOn != oldValue { watch() } } }
    @Published var player: AVPlayer? { didSet { if player !== oldValue { watch() } } }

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
/// The words, and the switch for them.
@MainActor
final class CaptionsOverlay {
    private let words: UIHostingController<CaptionsView>
    private let button: CaptionsSwitch

    /// The caller keeps it for as long as the player.
    init(_ captions: CaptionsOnScreen, on player: AVPlayerViewController) {
        words = UIHostingController(rootView: CaptionsView(captions: captions))
        button = CaptionsSwitch(captions)
        guard let overlay = player.contentOverlayView else { return }
        words.safeAreaRegions = []
        words.view.backgroundColor = .clear
        words.view.isUserInteractionEnabled = false
        words.view.fill(overlay)
        let place = InWindow { [weak player, button] in player.map(button.join) }
        place.isUserInteractionEnabled = false
        place.fill(overlay)
    }

    /// Says when it's on screen: only then are the player's own views in place.
    private final class InWindow: UIView {
        private let tell: () -> Void

        init(_ tell: @escaping () -> Void) {
            self.tell = tell
            super.init(frame: .zero)
        }

        required init?(coder: NSCoder) { fatalError("not from a file") }

        override func didMoveToWindow() {
            super.didMoveToWindow()
            if window != nil { tell() }
        }
    }
}

/// Turns captions on and off, on the video, in full screen too. It's there
/// as a video starts, and then comes and goes with the player's own
/// controls. The player doesn't say when it shows those, so this keeps the
/// same rules: a tap on the picture brings them or puts them away, and they
/// leave by themselves a few seconds after the last touch, unless the video
/// is paused.
@MainActor
final class CaptionsSwitch: UIView, UIGestureRecognizerDelegate {
    private let captions: CaptionsOnScreen
    private let button = UIButton(type: .custom)
    private var changes: Set<AnyCancellable> = []
    private var leaving: Task<Void, Never>?
    private var isPaused = true
    /// The player's own controls are there, as far as can be told.
    private var isUp = false
    private var isFull = false

    init(_ captions: CaptionsOnScreen) {
        self.captions = captions
        super.init(frame: .zero)
        button.accessibilityLabel = "Captions"
        button.addAction(UIAction { [weak self] _ in self?.toggle() }, for: .primaryActionTriggered)
        addSubview(button)

        captions.$isOn.sink { [weak self] in self?.draw($0) }.store(in: &changes)
        captions.$captions.map(\.isEmpty).removeDuplicates()
            .sink { [weak self] in self?.isHidden = $0 }.store(in: &changes)
        let player = captions.$player.compactMap { $0 }
        player.map { $0.publisher(for: \.currentItem?.presentationSize) }.switchToLatest()
            .receive(on: DispatchQueue.main)
            .sink { [weak self] _ in self?.setNeedsLayout() }.store(in: &changes)
        player.map { $0.publisher(for: \.timeControlStatus) }.switchToLatest()
            .map { $0 == .paused }.removeDuplicates().receive(on: DispatchQueue.main)
            .sink { [weak self] paused in
                guard let self else { return }
                isPaused = paused
                if button.alpha > 0 { come(up: isUp) }
            }.store(in: &changes)
    }

    required init?(coder: NSCoder) { fatalError("not from a file") }

    /// Goes over the player's picture and controls, in the view that holds
    /// both: the player takes that one to full screen, and back.
    func join(_ player: AVPlayerViewController) {
        guard superview == nil, var holder = player.contentOverlayView else { return }
        while let above = holder.superview, above !== player.view { holder = above }
        guard holder.superview != nil else { return }
        fill(holder)
        let taps = UITapGestureRecognizer(target: self, action: #selector(tapped))
        taps.cancelsTouchesInView = false
        taps.delegate = self
        holder.addGestureRecognizer(taps)
    }

    @objc private func tapped() {
        if isUp { go() } else { come(up: true) }
    }

    /// A touch on a control isn't a tap on the picture: it keeps them there.
    func gestureRecognizer(_ gestureRecognizer: UIGestureRecognizer, shouldReceive touch: UITouch) -> Bool {
        var on = touch.view
        while let view = on, !(view is UIControl) { on = view.superview }
        guard let control = on else { return true }
        come(up: control === button ? isUp : true)
        return false
    }

    /// The player has its own taps on the picture.
    func gestureRecognizer(
        _ gestureRecognizer: UIGestureRecognizer, shouldRecognizeSimultaneouslyWith other: UIGestureRecognizer
    ) -> Bool { true }

    private func toggle() {
        captions.isOn.toggle()
        UserDefaults.standard.set(captions.isOn, forKey: CaptionsOnScreen.key)
    }

    private func draw(_ isOn: Bool) {
        var look = UIButton.Configuration.filled()
        look.image = UIImage(systemName: isOn ? "captions.bubble.fill" : "captions.bubble")
        look.preferredSymbolConfigurationForImage = .init(pointSize: 15, weight: .medium)
        look.baseForegroundColor = isOn ? .black : .white
        look.baseBackgroundColor = isOn ? .white : .black.withAlphaComponent(0.55)
        look.cornerStyle = .capsule
        look.contentInsets = .zero
        // Smaller to see than to touch.
        look.background.backgroundInsets = .init(top: 4, leading: 4, bottom: 4, trailing: 4)
        button.configuration = look
        button.accessibilityValue = isOn ? "On" : "Off"
    }

    private func come(up: Bool) {
        isUp = up
        leaving?.cancel()
        fade(to: 1)
        guard !isPaused else { return }
        leaving = Task { [weak self] in
            try? await Task.sleep(for: .seconds(3))
            if !Task.isCancelled { self?.go() }
        }
    }

    private func go() {
        isUp = false
        leaving?.cancel()
        // Someone who can't see the video has no picture to tap.
        if !UIAccessibility.isVoiceOverRunning { fade(to: 0) }
    }

    private func fade(to alpha: CGFloat) {
        setNeedsLayout()
        guard button.alpha != alpha else { return }
        UIView.animate(withDuration: 0.25, delay: 0, options: [.beginFromCurrentState, .allowUserInteraction]) {
            self.button.alpha = alpha
        }
    }

    /// Only the button is touched here: the rest is the player's.
    override func hitTest(_ point: CGPoint, with event: UIEvent?) -> UIView? {
        let hit = super.hitTest(point, with: event)
        return hit === self ? nil : hit
    }

    override func layoutSubviews() {
        super.layoutSubviews()
        let picture = CaptionsView.picture(captions.player?.currentItem?.presentationSize, in: bounds.size)
        let isFull = bounds.size == window?.bounds.size
        // On the way to full screen or back, the player puts its controls away.
        if isFull != self.isFull {
            self.isFull = isFull
            go()
        }
        button.frame = Self.place(on: picture, in: bounds.size, clear: isFull ? safeAreaInsets : nil)
    }

    /// At the top of the picture, in the player's own column of buttons at
    /// the right, and under the one it has there (mute). In full screen
    /// they keep to the safe area (`clear`); in the page, near its edge.
    static func place(on picture: CGRect, in room: CGSize, clear: UIEdgeInsets?) -> CGRect {
        let size: CGFloat = 44
        let right = clear.map { max($0.right, 21) } ?? 5
        let mute = clear.map { max($0.top, 24) + 44 } ?? 47
        return CGRect(x: room.width - right - size, y: max(picture.minY, min(mute, room.height / 3)) + 4,
                      width: size, height: size)
    }
}

private extension UIView {
    func fill(_ holder: UIView) {
        frame = holder.bounds
        autoresizingMask = [.flexibleWidth, .flexibleHeight]
        holder.addSubview(self)
    }
}
#endif
