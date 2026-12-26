import SwiftUI
import LumiverbKit

/// One library's photos. Its name opens its details; the search button opens
/// a panel over the photos (`LibrarySearchPanel`) that searches this library
/// only.
struct LibraryPage: View {
    @ObservedObject var appState: iOSAppState
    @ObservedObject var browseState: BrowseState
    let library: Library
    @Binding var isSearchOpen: Bool
    let openDetails: () -> Void
    /// Carries the search on to every library, in the Search tab; nil when
    /// this is the only one.
    let searchAll: ((String) -> Void)?

    @Environment(\.readsOnly) private var readsOnly
    @State private var people: [PersonItem] = []
    @State private var isSharing = false

    /// Words or filters are on.
    private var isNarrowed: Bool {
        browseState.mode != .library || browseState.filters.hasActiveFilters
    }

    var body: some View {
        // Stacked, not a safeAreaInset over the photos: when the selection bar
        // came up there, the photos were drawn where they had been but took
        // taps where they should be, a row off.
        VStack(spacing: 0) {
            if isSearchOpen {
                LibrarySearchPanel(
                    browseState: browseState, library: library, people: people,
                    client: appState.client, searchAll: searchAll,
                    close: { withAnimation { isSearchOpen = false } }
                )
            } else {
                FilterChicletBar(browseState: browseState)
            }
            SelectionToolbarView(browseState: browseState, client: appState.client)
            photos
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .scrollDismissesKeyboard(.immediately)
        }
        .navigationTitle(library.name)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar { bar }
        .sharesSelected($isSharing, browseState: browseState, client: appState.client)
        .task(id: isSearchOpen) {
            if isSearchOpen { await loadPeople() }
        }
        .onDisappear {
            if browseState.isSelecting { browseState.clearSelection() }
        }
    }

    @ToolbarContentBuilder
    private var bar: some ToolbarContent {
        ToolbarItem(placement: .principal) {
            Button(action: openDetails) {
                HStack(spacing: 4) {
                    Text(library.name)
                        .font(.headline)
                        .lineLimit(1)
                    Image(systemName: "chevron.right")
                        .font(.caption2.weight(.semibold))
                        .foregroundColor(.secondary)
                }
            }
            .buttonStyle(.plain)
            .accessibilityLabel(library.name)
            .accessibilityHint("Opens the library's details")
        }
        ToolbarItem(placement: .topBarTrailing) {
            Button {
                withAnimation { isSearchOpen.toggle() }
            } label: {
                Label("Search this library", systemImage: "magnifyingglass")
            }
        }
        ToolbarItem(placement: .topBarTrailing) {
            Menu {
                // Nothing in the demo can be done with what's selected.
                if !readsOnly {
                    Button {
                        browseState.startSelecting()
                    } label: {
                        Label("Select photos", systemImage: "checkmark.circle")
                    }
                    .disabled(browseState.assets.isEmpty && browseState.searchResults.isEmpty)
                }
                share
                Button(action: openDetails) {
                    Label("Library details", systemImage: "info.circle")
                }
            } label: {
                Label("More", systemImage: "ellipsis")
            }
        }
    }

    /// What's selected; with nothing selected, the library as it's narrowed now.
    @ViewBuilder
    private var share: some View {
        let chosen = browseState.selectedAssetIds.count
        let isTooMany = chosen > 1 && !browseState.canAddToProjects
        if chosen > 0 {
            Button { isSharing = true } label: {
                Label(chosen == 1 ? "Share photo" : "Share \(chosen) photos", systemImage: "square.and.arrow.up")
                if isTooMany {
                    Text("Viewers can share one at a time")
                }
            }
            .disabled(browseState.isCompletingSelection || isTooMany)
        } else if let link = browseState.linkToList {
            ShareLink(item: link) {
                Label(isNarrowed ? "Share this search" : "Share link", systemImage: "square.and.arrow.up")
                if browseState.filters.goesByRatings {
                    Text("Others see their own favorites, stars and colors")
                }
            }
        }
    }

    // MARK: - Photos

    @ViewBuilder
    private var photos: some View {
        switch browseState.mode {
        case .search where browseState.isSearching:
            ProgressView()
        case .search where browseState.searchResults.isEmpty:
            if browseState.error != nil { didNotLoad } else { nothingFound }
        case .search:
            SearchResultsGrid(browseState: browseState, client: appState.client)
                .refreshable { await browseState.executeSearch() }
                .environment(\.gridFooter, everywhereToo)
        case .library where !browseState.assets.isEmpty:
            MediaGridView(browseState: browseState, client: appState.client) {
                EmptyView()
            }
            .refreshable {
                await browseState.refreshCurrent()
                await appState.reloadLibraries()
            }
            .environment(\.gridFooter, isNarrowed ? everywhereToo : nil)
        case .library where browseState.libraryChangeError != nil:
            didNotLoad
        case .library where browseState.hasMoreAssets:
            ProgressView()
        case .library where isNarrowed:
            nothingFound
        default:
            ContentUnavailableView("No photos yet", systemImage: "photo.on.rectangle.angled")
                .task { await appState.reloadLibraries() } // or it was deleted
        }
    }

    private var nothingFound: some View {
        ContentUnavailableView {
            Label("Nothing found", systemImage: "magnifyingglass")
        } description: {
            Text("Nothing in \(library.name) matches.")
        } actions: {
            Button("Clear search") { browseState.clearSearchAndFilters() }
            if let searchAll {
                Button("Search all libraries") { searchAll(browseState.wordsSearched) }
            }
        }
    }

    private var didNotLoad: some View {
        ContentUnavailableView {
            Label("Couldn't load the photos", systemImage: "wifi.exclamationmark")
        } description: {
            Text(browseState.libraryChangeError ?? browseState.error ?? "")
        } actions: {
            Button("Try again") {
                Task {
                    if browseState.mode == .search {
                        await browseState.executeSearch()
                    } else {
                        await browseState.refreshCurrent()
                    }
                }
            }
        }
    }

    /// After the last photo found here.
    private var everywhereToo: AnyView? {
        searchAll.map { searchAll in
            AnyView(Button("Search all libraries") { searchAll(browseState.wordsSearched) }
                .font(.subheadline)
                .padding(.vertical, 16))
        }
    }

    /// Those with a face in this library, by how many photos they're in. Kept
    /// as they are if it can't be asked: the rest of the panel still works.
    private func loadPeople() async {
        guard let client = appState.client else { return }
        let found: PersonListResponse? = try? await client.get(
            "/v1/people", query: ["library_id": library.libraryId, "limit": "50"])
        if let found { people = found.items }
    }
}
