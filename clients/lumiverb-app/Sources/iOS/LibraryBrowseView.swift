import SwiftUI
import LumiverbKit

/// The Photos tab: a card for each library, which opens its page
/// (`LibraryPage`), and from there its details.
struct LibraryBrowseView: View {
    /// A page opened from the list. All of them are in one list of pages:
    /// one that opens the next with a rule of its own
    /// (`navigationDestination(isPresented:)`) made SwiftUI lay both out
    /// without end.
    private enum Page: Hashable {
        case library(String)
        case details(String)

        var libraryId: String {
            switch self {
            case .library(let id), .details(let id): id
            }
        }
    }

    @ObservedObject var appState: iOSAppState
    @ObservedObject var browseState: BrowseState
    /// Carries a library's search, with these words, on to every library.
    let searchAll: (String) -> Void

    /// Preview asset IDs per library for 2x2 thumbnail grids.
    @State private var libraryPreviews: [String: [String]] = [:]
    /// The library open last time has been opened again, or there was none:
    /// going back to the list stays there.
    @State private var hasReopenedLast = false
    @State private var pages: [Page] = []
    /// The open library's search panel.
    @State private var isSearchOpen = false

    var body: some View {
        NavigationStack(path: $pages) {
            libraryPickerGrid
                .navigationTitle("Libraries")
                .navigationDestination(for: Page.self) { page in
                    if let library = appState.libraries.first(where: { $0.libraryId == page.libraryId }) {
                        self.page(page, of: library)
                    } else {
                        noLongerHere
                    }
                }
        }
        // Lightbox is presented from MainTabView at the top level so
        // it works from any tab. No fullScreenCover here.
        .onChange(of: pages) {
            guard case .library(let id)? = pages.first else {
                browseState.selectedLibraryId = nil
                return
            }
            guard id != browseState.selectedLibraryId else { return }
            isSearchOpen = false
            browseState.selectedLibraryId = id
            browseState.handleSelectedLibraryChange()
        }
        .onAppear {
            restoreLastOpenedLibrary()
        }
    }

    @ViewBuilder
    private func page(_ page: Page, of library: Library) -> some View {
        switch page {
        case .library(let id):
            LibraryPage(
                appState: appState,
                browseState: browseState,
                library: library,
                isSearchOpen: $isSearchOpen,
                openDetails: { pages.append(.details(id)) },
                searchAll: appState.libraries.count > 1 ? searchAll : nil
            )
        case .details(let id):
            LibraryDetailsView(appState: appState, libraryId: id) {
                isSearchOpen = true
                pages.removeLast()
            }
        }
    }

    /// Instead of an open library's pages, once it's gone from the list.
    private var noLongerHere: some View {
        ContentUnavailableView {
            Label("This library is no longer here", systemImage: "photo.stack")
        } description: {
            Text("It was deleted, or it isn't shared with you any more.")
        } actions: {
            Button("All libraries") { pages = [] }
        }
    }

    // MARK: - Library picker grid

    private var libraryPickerGrid: some View {
        ScrollView {
            if appState.isDemo {
                DemoNotice()
                    .padding(.horizontal)
            }
            LazyVGrid(
                columns: [GridItem(.flexible()), GridItem(.flexible())],
                spacing: 12
            ) {
                ForEach(appState.libraries) { lib in
                    Button {
                        pages = [.library(lib.libraryId)]
                    } label: {
                        LibraryCardView(
                            library: lib,
                            previewAssetIds: libraryPreviews[lib.libraryId] ?? [],
                            client: appState.client
                        )
                    }
                    .buttonStyle(.plain)
                }
            }
            .padding(.horizontal, 12)
            .padding(.top, 8)
        }
        .refreshable {
            // In a task of its own: a change in the list draws this view
            // again, which cancels the pull's.
            await Task {
                await appState.reloadLibraries()
                await refreshAllPreviews()
            }.value
        }
        // Over the list, which can still be pulled down.
        .overlay {
            if appState.libraries.isEmpty {
                ContentUnavailableView(
                    "No Libraries",
                    systemImage: "photo.stack",
                    description: Text("No libraries available on this server")
                )
                .allowsHitTesting(false)
            }
        }
        // Use an unstructured Task in onAppear (rather than `.task`)
        // so the fetch survives a transient view teardown — `.task`
        // cancels its work when the view disappears, which surfaces
        // as a `cancelled` URL error and leaves us with no preview
        // data. Same pattern as PeopleView.
        .onAppear {
            Task {
                await appState.reloadLibraries()
                await fetchAllPreviews()
            }
        }
        .onChange(of: appState.libraries.map(\.libraryId)) {
            Task { await fetchAllPreviews() }
        }
    }

    // MARK: - Preview fetching

    /// Fetch previews for libraries that have none yet (initial load, or
    /// nothing was in it). Skips the others so re-renders don't re-hit the
    /// network.
    private func fetchAllPreviews() async {
        guard let client = appState.client else { return }
        // Snapshot which libraries already have previews. Reading
        // libraryPreviews once up front avoids the SwiftUI struct/state
        // capture trap where the closure sees a stale snapshot.
        let alreadyFetched = libraryPreviews
        await withTaskGroup(of: (String, [String]).self) { group in
            for lib in appState.libraries {
                guard alreadyFetched[lib.libraryId]?.isEmpty ?? true else { continue }
                group.addTask {
                    let ids = await Self.fetchPreviewIds(
                        client: client, libraryId: lib.libraryId
                    )
                    return (lib.libraryId, ids)
                }
            }
            for await (libId, ids) in group {
                libraryPreviews[libId] = ids
            }
        }
    }

    /// Force-refresh: re-fetch every library's previews and atomically
    /// swap. Builds a new dict locally so SwiftUI's @State capture
    /// semantics don't make the workers see a stale snapshot.
    private func refreshAllPreviews() async {
        guard let client = appState.client else { return }
        var newPreviews: [String: [String]] = [:]
        await withTaskGroup(of: (String, [String]).self) { group in
            for lib in appState.libraries {
                group.addTask {
                    let ids = await Self.fetchPreviewIds(
                        client: client, libraryId: lib.libraryId
                    )
                    return (lib.libraryId, ids)
                }
            }
            for await (libId, ids) in group {
                newPreviews[libId] = ids
            }
        }
        // Atomic swap — never empty the dict before the new data lands,
        // so cards don't flash to the cover_asset_id fallback.
        libraryPreviews = newPreviews
    }

    private static func fetchPreviewIds(
        client: APIClient, libraryId: String
    ) async -> [String] {
        do {
            // Use the f= filter prefix syntax — query endpoint ignores
            // library_id as a plain query param.
            let response: QueryResponse = try await client.get(
                "/v1/query",
                queryItems: [
                    URLQueryItem(name: "f", value: "library:\(libraryId)"),
                    URLQueryItem(name: "limit", value: "4"),
                ]
            )
            return response.items.map(\.assetId)
        } catch {
            return []
        }
    }

    // MARK: - Last-opened library restore

    private func restoreLastOpenedLibrary() {
        guard !hasReopenedLast else { return }
        hasReopenedLast = true
        guard let lastId = UserDefaults.standard.string(forKey: "lastLibraryId") else { return }
        guard appState.libraries.contains(where: { $0.libraryId == lastId }) else { return }
        pages = [.library(lastId)]
    }
}

/// Says so when the session is trying the demo, as the web app's banner does.
struct DemoNotice: View {
    var body: some View {
        Label("You're trying Lumiverb as a viewer. You can look around, but not change anything.",
              systemImage: "eye")
            .font(.footnote)
            .foregroundColor(.secondary)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.vertical, 8)
    }
}
