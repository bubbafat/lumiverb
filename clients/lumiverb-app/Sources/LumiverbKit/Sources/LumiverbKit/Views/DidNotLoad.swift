import SwiftUI

/// Beside a list that's shown, when some of it didn't come: why, and Try again.
public struct SomeDidNotLoad: View {
    let message: String
    let again: () async -> Void

    public init(_ message: String, again: @escaping () async -> Void) {
        self.message = message
        self.again = again
    }

    public var body: some View {
        HStack {
            Text(message)
                .foregroundColor(.red)
                .font(.caption)
                .copiesWhenHeld(message)
            Spacer()
            Button("Try again") { Task { await again() } }
                .controlSize(.small)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 8)
    }
}

/// In place of a list that couldn't be loaded: why, and Try again. An empty list says something else, that there's
/// nothing in it.
public struct DidNotLoad: View {
    let message: String
    let again: () async -> Void

    public init(_ message: String, again: @escaping () async -> Void) {
        self.message = message
        self.again = again
    }

    public var body: some View {
        VStack(spacing: 12) {
            Text(message)
                .multilineTextAlignment(.center)
                .foregroundColor(.secondary)
                .copiesWhenHeld(message)
            Button("Try again") { Task { await again() } }
        }
        .padding(.horizontal, 24)
        .frame(maxWidth: .infinity)
    }
}
