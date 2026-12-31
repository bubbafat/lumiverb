import SwiftUI

/// Draws `BrowseState.notice` at the bottom: one line (with a warning mark
/// when it's a problem), Undo when there is something to undo, and a way to
/// dismiss it. It slides in and out, or fades with Reduce Motion on, and a
/// problem taps back. It leaves by itself after a few seconds, but stays
/// with VoiceOver on, where reaching Undo takes longer.
public struct NoticeView: View {
    @ObservedObject private var browseState: BrowseState
    @Environment(\.accessibilityVoiceOverEnabled) private var voiceOver
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    public init(browseState: BrowseState) {
        self.browseState = browseState
    }

    public var body: some View {
        ZStack {
            if let notice = browseState.notice {
                bar(notice)
                    .transition(Theme.Motion.slide(from: .bottom, reduceMotion: reduceMotion))
            }
        }
        .animation(Theme.Motion.standard, value: browseState.notice?.id)
        .sensoryFeedback(.error, trigger: browseState.notice?.id) { _, _ in
            browseState.notice?.isProblem == true
        }
    }

    private func bar(_ notice: Notice) -> some View {
            HStack(spacing: 12) {
                if notice.isProblem {
                    Image(systemName: "exclamationmark.triangle.fill")
                        .foregroundStyle(Theme.error)
                        .accessibilityHidden(true)
                }
                Text(notice.text)
                    .font(.subheadline)
                    .fixedSize(horizontal: false, vertical: true)
                    .copiesWhenHeld(notice.isProblem ? notice.text : nil)
                Spacer(minLength: 0)
                if let id = notice.undoTrashOf {
                    Button {
                        Task { await browseState.undoTrash(of: id) }
                    } label: {
                        Text("Undo").finger()
                    }
                    .font(.subheadline.weight(.semibold))
                }
                Button {
                    browseState.notice = nil
                } label: {
                    Image(systemName: "xmark")
                        .foregroundStyle(.secondary)
                        .finger()
                }
                .accessibilityLabel("Dismiss")
            }
            .buttonStyle(.borderless)
            .padding(.leading, 16)
            .padding(.trailing, 2)
            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: Theme.Corner.card))
            // A line, not a band across a Mac's window.
            .frame(maxWidth: 560)
            .padding(.horizontal, 12)
            .padding(.bottom, 8)
            .accessibilityElement(children: .contain)
            .task(id: notice.id) {
                // After the screen has settled, or VoiceOver drops it.
                try? await Task.sleep(for: .seconds(0.6))
                guard !Task.isCancelled else { return }
                // Heard as it's seen: a problem's mark is said.
                AccessibilityNotification.Announcement(notice.isProblem ? "Problem: \(notice.text)" : notice.text).post()
                guard !voiceOver else { return }
                try? await Task.sleep(for: .seconds(notice.seconds))
                guard !Task.isCancelled, browseState.notice?.id == notice.id else { return }
                browseState.notice = nil
            }
    }
}
