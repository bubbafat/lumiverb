import SwiftUI

extension View {
    /// Touching and holding this view copies `text`, says "Copied" for a
    /// moment and taps back. VoiceOver has it as the action Copy. Nil: nothing.
    ///
    /// For error messages: they are copied whole, even when only the first
    /// lines are drawn.
    public func copiesWhenHeld(_ text: String?) -> some View {
        modifier(CopiesWhenHeld(text: text))
    }
}

private struct CopiesWhenHeld: ViewModifier {
    let text: String?
    @State private var copies = 0
    @State private var saysCopied = false

    func body(content: Content) -> some View {
        if let text {
            content
                .contentShape(Rectangle())
                .onLongPressGesture { copy(text) }
                .accessibilityAction(named: "Copy") { copy(text) }
                .sensoryFeedback(.success, trigger: copies)
                .overlay {
                    if saysCopied {
                        // Not a Label: a list lays those out as its own rows.
                        Text("\(Image(systemName: "checkmark")) Copied")
                            .font(.footnote.weight(.semibold))
                            .foregroundStyle(.white)
                            .padding(.horizontal, 12)
                            .padding(.vertical, 6)
                            .background(Color.accentColor, in: Capsule())
                            .fixedSize()
                            .allowsHitTesting(false)
                            .accessibilityHidden(true)
                            .transition(.opacity)
                    }
                }
                .task(id: copies) {
                    guard copies > 0 else { return }
                    try? await Task.sleep(for: .seconds(1.5))
                    guard !Task.isCancelled else { return }
                    withAnimation { saysCopied = false }
                }
        } else {
            content
        }
    }

    private func copy(_ text: String) {
        copyToPasteboard(text)
        copies += 1
        withAnimation { saysCopied = true }
        AccessibilityNotification.Announcement("Copied").post()
    }
}

@MainActor
func copyToPasteboard(_ text: String) {
    #if os(macOS)
    NSPasteboard.general.clearContents()
    NSPasteboard.general.setString(text, forType: .string)
    #else
    UIPasteboard.general.string = text
    #endif
}
