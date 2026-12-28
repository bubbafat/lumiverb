import SwiftUI

/// Under a name box: the people already named like what's being typed, to
/// pick one instead of typing the rest. Nearest first, as the server says
/// (`PersonItem.named(like:client:)`): the name itself, then names that start
/// with it, names it's in, and last the near misses.
///
/// Without it a name box said nothing of who was there, and typing a name
/// someone already has made a second person of that name.
///
/// A box that can make a new person gives `new`: the list then ends with a
/// row that says so, `New person "…"`, unless someone listed has that very
/// name. Every choice is a row that says what it does, so the box needs no
/// button beside it: a button that took whatever was typed made a person of
/// half a name when the one meant was listed just above it.
public struct NamedLikeList: View {
    let typed: String
    let client: APIClient?
    let new: ((String) -> Void)?
    let pick: (PersonItem) -> Void

    @State private var people: [PersonItem] = []
    /// What was typed when `people` was looked up. The last row waits for the answer to what's
    /// typed now: shown sooner, it would be where the first name lands a moment later, and a
    /// tap meant for it would pick that person.
    @State private var lookedUp = ""

    public init(typed: String, client: APIClient?, new: ((String) -> Void)? = nil, pick: @escaping (PersonItem) -> Void) {
        self.typed = typed
        self.client = client
        self.new = new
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
            if let new, lookedUp == typed, let name = PersonItem.newName(typed: typed, among: people) {
                Button { new(name) } label: { newRow(name) }
                    .buttonStyle(.plain)
                    .accessibilityLabel("New person, \(name)")
                    .accessibilityHint("Names them as a new person")
            }
        }
        // A new letter ends the look-up for the one before (task(id:) cancels it).
        .task(id: typed) {
            if let found = await PersonItem.named(likeTyped: typed, client: client) {
                people = found
                lookedUp = typed
            }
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

    /// Last, and plainer than a person's row: it makes someone, where theirs picks someone.
    private func newRow(_ name: String) -> some View {
        HStack(spacing: 6) {
            Image(systemName: "person.crop.circle.badge.plus")
                .foregroundColor(.secondary)
            Text(Self.newPerson(name))
                .font(.callout)
                .lineLimit(1)
                .truncationMode(.middle)
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 8)
        .frame(maxWidth: .infinity, alignment: .leading)
        .overlay(RoundedRectangle(cornerRadius: 6).stroke(Color.secondary.opacity(0.35), lineWidth: 1))
        .contentShape(Rectangle())
    }

    static func photos(_ count: Int) -> String { count == 1 ? "1 photo" : "\(count.formatted()) photos" }

    static func newPerson(_ name: String) -> String { "New person \u{201C}\(name)\u{201D}" }
}
