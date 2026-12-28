import SwiftUI

/// Under a name box: the people already named like what's being typed, to
/// pick one instead of typing the rest. Nearest first, as the server says
/// (`PersonItem.named(like:client:)`): the name itself, then names that start
/// with it, names it's in, and last the near misses.
///
/// Without it a name box said nothing of who was there, and typing a name
/// someone already has made a second person of that name.
public struct NamedLikeList: View {
    let typed: String
    let client: APIClient?
    let pick: (PersonItem) -> Void

    @State private var people: [PersonItem] = []

    public init(typed: String, client: APIClient?, pick: @escaping (PersonItem) -> Void) {
        self.typed = typed
        self.client = client
        self.pick = pick
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            ForEach(people) { person in
                Button { pick(person) } label: { row(person) }
                    .buttonStyle(.plain)
                    .accessibilityLabel("\(person.displayName), \(Self.photos(person.faceCount))")
                    .accessibilityHint("Names them as this person")
            }
        }
        // A new letter ends the look-up for the one before (task(id:) cancels it).
        .task(id: typed) {
            if let found = await PersonItem.named(likeTyped: typed, client: client) { people = found }
        }
    }

    private func row(_ person: PersonItem) -> some View {
        HStack(spacing: 6) {
            Image(systemName: "person.crop.circle.badge.checkmark")
                .foregroundColor(.accentColor)
            VStack(alignment: .leading, spacing: 1) {
                Text(person.displayName)
                    .font(.callout)
                    .lineLimit(1)
                Text(Self.photos(person.faceCount))
                    .font(.caption2)
                    .foregroundColor(.secondary)
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 4)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.accentColor.opacity(0.12))
        .cornerRadius(6)
        .contentShape(Rectangle())
    }

    static func photos(_ count: Int) -> String { count == 1 ? "1 photo" : "\(count.formatted()) photos" }
}
