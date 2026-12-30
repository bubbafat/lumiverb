import SwiftUI
import LumiverbKit

/// At launch, while the session kept from last time is opened: the mark,
/// exactly where the launch screen drew it, breathing. Then the photos, or
/// the sign-in form with what went wrong.
///
/// The launch screen is a still picture the system shows before any of the
/// app runs (`UILaunchScreen` in Info.plist: the `Mark` picture on the
/// system's background, centered on the whole screen at the picture's own
/// size). This draws the same picture at the same size in the same place,
/// so the first frame the app draws is the one already on screen, and only
/// then starts to move.
struct OpeningView: View {
    @ObservedObject var appState: iOSAppState
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    /// The `Mark` picture's own size, which is what the launch screen draws.
    static let markSize: CGFloat = 96

    @State private var breathes = false
    @State private var saysWhere = false
    @State private var offersWayOut = false

    var body: some View {
        ZStack {
            Color(.systemBackground)
            BrandMark(size: Self.markSize)
                .scaleEffect(breathes ? Theme.Motion.breathScale(reduceMotion: reduceMotion) : 1)
                .frame(width: Self.markSize, height: Self.markSize)
                // Under the mark, and never moving it.
                .overlay(alignment: .top) {
                    waiting
                        .frame(width: 280)
                        .offset(y: Self.markSize + 24)
                }
        }
        // The middle of the whole screen, as the launch screen has it: the
        // middle of the safe area is lower, by half of what the top of an
        // iPhone takes over the bottom.
        .ignoresSafeArea()
        .task { await appState.restoreLastSession() }
        .task {
            withAnimation(Theme.Motion.breathe) { breathes = true }
            // A session that opens at once says nothing: the mark, then the photos.
            try? await Task.sleep(for: Theme.Motion.spinnerAfter)
            guard !Task.isCancelled else { return }
            withAnimation(Theme.Motion.standard) { saysWhere = true }
            try? await Task.sleep(for: Theme.Motion.wayOutAfter)
            guard !Task.isCancelled else { return }
            withAnimation(Theme.Motion.standard) { offersWayOut = true }
        }
    }

    private var waiting: some View {
        VStack(spacing: 16) {
            HStack(spacing: 8) {
                // With Reduce Motion on the mark is still: this says the app is alive.
                if reduceMotion { ProgressView() }
                Text("Opening \(appState.openingServer ?? "your photos")…")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
            }
            .opacity(saysWhere ? 1 : 0)
            .accessibilityHidden(!saysWhere)

            Button("Cancel") { appState.stopOpening() }
                .frame(minHeight: Theme.minTap)
                .opacity(offersWayOut ? 1 : 0)
                .disabled(!offersWayOut)
                .accessibilityHidden(!offersWayOut)
        }
    }
}
