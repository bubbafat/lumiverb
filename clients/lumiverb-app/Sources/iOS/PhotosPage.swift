import SwiftUI
import LumiverbKit

/// One library's photos, or several libraries' together. The search button
/// opens a panel over the photos (`LibrarySearchPanel`) that searches what's
/// shown here only.
struct PhotosPage: View {
    @ObservedObject var appState: iOSAppState
    @ObservedObject var browseState: BrowseState
    /// Those shown here.
    let libraries: [Library]
    /// How many libraries were left out of these.
    var leftOut = 0
    @Binding var isSearchOpen: Bool
    /// From the library's name. Nil: several are shown together.
    var openDetails: (() -> Void)?
    /// From the Libraries button. Nil: one library is shown.
    var openLibraries: (() -> Void)?
    /// Carries the search on to every library, in the Search tab; nil when
    /// they're all shown here.
    let searchAll: ((String) -> Void)?

    @Environment(\.readsOnly) private var readsOnly
    @State private var people: [PersonItem] = []
    @State private var isSharing = false

    /// The one library shown; nil for several together.
    private var library: Library? { openDetails == nil ? nil : libraries.first }
    private var name: String { library?.name ?? "Photos" }
    private var isReadingIn: Bool { libraries.contains(where: \.isReadingIn) }
    /// Photos may come by themselves: look again now and then.
    private var isWaiting: Bool {
        isReadingIn || (browseState.assets.isEmpty && !browseState.hasMoreAssets && !isNarrowed)
    }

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
                    browseState: browseState, prompt: library.map { "Search \($0.name)" } ?? "Search your photos",
                    people: people, client: appState.client, searchAll: searchAll,
                    close: { withAnimation { isSearchOpen = false } }
                )
            } else {
                FilterChicletBar(browseState: browseState)
            }
            SelectionToolbarView(browseState: browseState, client: appState.client)
            if leftOut > 0, let openLibraries {
                aboutTheList("Leaving out \(leftOut) \(leftOut == 1 ? "library" : "libraries")") {
                    Button("Show", action: openLibraries)
                        .accessibilityHint("Opens the page of libraries")
                }
            }
            if isReadingIn {
                aboutTheList("Adding your photos") { ProgressView().controlSize(.mini) }
            }
            photos
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .scrollDismissesKeyboard(.immediately)
        }
        .navigationTitle(name)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar { bar }
        .sharesSelected($isSharing, browseState: browseState, client: appState.client)
        .task(id: isSearchOpen) {
            if isSearchOpen { await loadPeople() }
        }
        // Back on this page: a library may have come, or gone.
        .task { await appState.reloadLibraries() }
        .task(id: isWaiting) {
            while isWaiting, !Task.isCancelled {
                try? await Task.sleep(for: .seconds(15))
                await appState.reloadLibraries()
                if browseState.assets.isEmpty { await browseState.refreshCurrent() }
            }
        }
        .onDisappear {
            if browseState.isSelecting { browseState.clearSelection() }
        }
    }

    private func aboutTheList(_ words: String, @ViewBuilder more: () -> some View) -> some View {
        HStack(spacing: 8) {
            Text(words).foregroundColor(.secondary)
            more()
            Spacer(minLength: 0)
        }
        .font(.subheadline)
        .frame(minHeight: 36)
        .padding(.horizontal, 12)
    }

    @ToolbarContentBuilder
    private var bar: some ToolbarContent {
        if let openLibraries { LibrariesButton(open: openLibraries) }
        if let openDetails {
            ToolbarItem(placement: .principal) {
                Button(action: openDetails) {
                    HStack(spacing: 4) {
                        Text(name)
                            .font(.headline)
                            .lineLimit(1)
                        Image(systemName: "chevron.right")
                            .font(.caption2.weight(.semibold))
                            .foregroundColor(.secondary)
                    }
                }
                .buttonStyle(.plain)
                .accessibilityLabel(name)
                .accessibilityHint("Opens the library's details")
            }
        }
        ToolbarItem(placement: .topBarTrailing) {
            Button {
                withAnimation { isSearchOpen.toggle() }
            } label: {
                Label(library == nil ? "Search these photos" : "Search this library", systemImage: "magnifyingglass")
            }
        }
        // The demo's viewer can do nothing with several libraries' photos.
        if !readsOnly || openDetails != nil {
            ToolbarItem(placement: .topBarTrailing) {
                Menu {
                    if !readsOnly {
                        Button {
                            browseState.startSelecting()
                        } label: {
                            Label("Select photos", systemImage: "checkmark.circle")
                        }
                        .disabled(browseState.assets.isEmpty && browseState.searchResults.isEmpty)
                    }
                    share
                    if let openDetails {
                        Button(action: openDetails) {
                            Label("Library details", systemImage: "info.circle")
                        }
                    }
                } label: {
                    Label("More", systemImage: "ellipsis")
                }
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
            .environment(\.gridHeader, appState.isDemo && !isNarrowed
                         ? AnyView(DemoNotice().padding(.horizontal, 8)) : nil)
            .environment(\.gridFooter, isNarrowed ? everywhereToo : nil)
        case .library where browseState.libraryChangeError != nil:
            didNotLoad
        case .library where browseState.hasMoreAssets:
            WaitingView()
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
            Text(library.map { "Nothing in \($0.name) matches." } ?? "None of these photos match.")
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

    /// Those with a face in this library (or any, for several), by how many
    /// photos they're in. Kept as they are if it can't be asked: the rest of
    /// the panel still works.
    private func loadPeople() async {
        guard let client = appState.client else { return }
        var asked = ["limit": "50"]
        if let library { asked["library_id"] = library.libraryId }
        let found: PersonListResponse? = try? await client.get("/v1/people", query: asked)
        if let found { people = found.items }
    }
}
