import SwiftUI
import LumiverbKit

/// Search and filters for the photos under it (`PhotosPage`): they narrow as
/// each is picked. Everything that narrows them is here to see and to let go
/// of: the words in the field, the choices below it, and after those what
/// else is on (a camera, a lens or a tag tapped in a photo's details, a
/// folder). What's on stays above the photos as chips when this closes
/// (`FilterChicletBar`).
struct LibrarySearchPanel: View {
    @ObservedObject var browseState: BrowseState
    let prompt: String
    /// Who is in them, most photos first.
    let people: [PersonItem]
    let client: APIClient?
    /// Carries these words and filters on to every library; nil when they're
    /// all here.
    let searchAll: ((String) -> Void)?
    let close: () -> Void

    @State private var words: String

    init(browseState: BrowseState, prompt: String, people: [PersonItem], client: APIClient?,
         searchAll: ((String) -> Void)?, close: @escaping () -> Void) {
        self.browseState = browseState
        self.prompt = prompt
        self.people = people
        self.client = client
        self.searchAll = searchAll
        self.close = close
        _words = State(initialValue: browseState.wordsSearched)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 12) {
                field
                Button("Done") {
                    search()
                    close()
                }
                .frame(minHeight: 44)
            }
            .padding(.horizontal)

            FilterPicks(browseState: browseState, people: people, client: client)

            // What the choices above don't show. Without these, opening the
            // search hid half of what it was narrowed by.
            FilterChicletBar(browseState: browseState, besides: BrowseFilter.picks, wraps: true, saysWords: false)

            if let searchAll {
                Button {
                    searchAll(words)
                } label: {
                    Label("Search all libraries", systemImage: "magnifyingglass")
                        .font(.subheadline)
                        .frame(minHeight: 32)
                }
                .padding(.horizontal)
            }
        }
        .padding(.vertical, 8)
        .background(.bar)
        // Cleared from the page: "Clear search" when nothing was found.
        .onChange(of: browseState.wordsSearched) { _, now in words = now }
    }

    private var field: some View {
        HStack(spacing: 8) {
            Image(systemName: "magnifyingglass")
                .foregroundColor(.secondary)
                .accessibilityHidden(true)
            TextField(prompt, text: $words)
                .submitLabel(.search)
                .autocorrectionDisabled()
                .onSubmit(search)
            if !words.isEmpty {
                Button {
                    words = ""
                    search()
                } label: {
                    Image(systemName: "xmark.circle.fill")
                        .foregroundColor(.secondary)
                        .frame(minWidth: 32, minHeight: 44)
                        .contentShape(Rectangle())
                }
                .accessibilityLabel("Clear")
            }
        }
        .padding(.leading, 12)
        .padding(.trailing, 6)
        .frame(minHeight: 44)
        .background(.quaternary, in: RoundedRectangle(cornerRadius: 12))
    }

    /// Search for what's typed, unless that's what is shown already.
    private func search() {
        guard words.trimmingCharacters(in: .whitespacesAndNewlines) != browseState.wordsSearched else { return }
        Task { await browseState.search(for: words) }
    }
}
