import SwiftUI

/// Draws a list that is asked of the server (`Loaded`), the same way on
/// every page:
///
/// - not known yet: `WaitingView`, which is nothing for a moment and then a
///   spinner
/// - it didn't come: why, and Try again
/// - the server said there is nothing: `nothing`
/// - otherwise: `content`
///
/// "Nothing here" is said only of an answer that is empty, never of one
/// that hasn't come. A page that worked this out for itself, from an empty
/// list and a loading flag, got it wrong for the moment after the list was
/// cleared. So pages don't: `tests/test_app_loaded.py`.
public struct WhenLoaded<Subject: Hashable, Value: Collection, Content: View, Nothing: View>: View {
    private let loaded: Loaded<Subject, Value>
    private let fills: Bool
    private let again: () async -> Void
    private let nothing: Nothing
    private let content: (Value) -> Content

    /// - Parameter fills: the list is all there is on the page, so a wait or
    ///   a problem sits in the middle of it. Otherwise it sits under what is
    ///   above the list.
    public init(
        _ loaded: Loaded<Subject, Value>,
        fills: Bool = false,
        again: @escaping () async -> Void,
        @ViewBuilder nothing: () -> Nothing,
        @ViewBuilder content: @escaping (Value) -> Content
    ) {
        self.loaded = loaded
        self.fills = fills
        self.again = again
        self.nothing = nothing()
        self.content = content
    }

    public var body: some View {
        if let value = loaded.value {
            if value.isEmpty { nothing } else { content(value) }
        } else if let problem = loaded.problem {
            placed(DidNotLoad(problem, again: again))
        } else {
            placed(WaitingView())
        }
    }

    @ViewBuilder
    private func placed(_ view: some View) -> some View {
        if fills {
            view.frame(maxWidth: .infinity, maxHeight: .infinity)
        } else {
            view.frame(maxWidth: .infinity).padding(.top, 60)
        }
    }
}
