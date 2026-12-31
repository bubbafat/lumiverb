import SwiftUI
import LumiverbKit

/// Post-login root view. Tab bar mirrors Google Photos layout:
/// Photos, Collections, People, Search, Settings.
///
/// Trying the demo (`iOSAppState.isDemo`), a session that may only read,
/// leaves out Collections and every control that changes something
/// (`\.readsOnly`), as the web app does.
///
/// Owns the shared `BrowseState` (a library's page, Collections and People), the
/// Photos tab's own for several libraries together, and the Search tab's,
/// which searches every library; injects the cache bundle +
/// collections state into the SwiftUI environment so all descendant
/// views can read them via `@Environment`.
struct MainTabView: View {
    private enum Tab { case photos, collections, people, search, settings }

    @ObservedObject var appState: iOSAppState
    let backup: BackupState
    @State private var tab = Tab.photos
    @StateObject private var browseState: BrowseState
    @StateObject private var togetherState: BrowseState
    @StateObject private var searchState: BrowseState
    @StateObject private var peopleState: PeopleState
    @StateObject private var collectionsState: CollectionsState
    @StateObject private var clusterReviewState: ClusterReviewState
    @StateObject private var networkMonitor = NetworkMonitor()
    @Environment(\.scenePhase) private var scenePhase

    private let cacheBundle: CacheBundle

    init(appState: iOSAppState, backup: BackupState) {
        self.appState = appState
        self.backup = backup

        let context = iOSBrowseAppContext(appState: appState)
        self._browseState = StateObject(wrappedValue: BrowseState(appContext: context, scope: .openLibrary))
        self._togetherState = StateObject(wrappedValue: BrowseState(appContext: context, scope: .librariesTogether))
        self._searchState = StateObject(wrappedValue: BrowseState(appContext: context, scope: .everyLibrary))
        self._peopleState = StateObject(wrappedValue: PeopleState(client: appState.client))
        self._collectionsState = StateObject(wrappedValue: CollectionsState(client: appState.client, auth: appState.authManager))
        self._clusterReviewState = StateObject(wrappedValue: ClusterReviewState(client: appState.client))

        self.cacheBundle = CacheBundle(
            proxies: MemoryImageCache(name: "ios.proxies"),
            thumbnails: IOSThumbnailDiskCache()
        )
    }

    /// Where an opened photo grows out of: its cell (`PhotoZoom`).
    @Namespace private var zoomSpace

    private func zoom(_ tab: Tab) -> PhotoZoom { PhotoZoom(space: zoomSpace, scope: "\(tab)") }

    var body: some View {
        TabView(selection: $tab) {
            // It has a NavigationStack of its own.
            PhotosTab(
                appState: appState,
                browseState: browseState,
                togetherState: togetherState,
                searchAll: { words, page in
                    tab = .search
                    Task { await searchState.search(for: words, filteredLike: page) }
                }
            )
            .fullScreenCover(isPresented: lightbox(togetherState)) {
                iOSLightboxView(browseState: togetherState, client: appState.client)
                    .opensFromCell(togetherState.selectedAssetId, in: togetherState.scope, zoom: zoom(.photos))
            }
            .environment(\.photoZoom, zoom(.photos))
            .tag(Tab.photos)
            .tabItem {
                Label("Photos", systemImage: "photo.fill")
            }

            if !appState.isDemo {
                NavigationStack {
                    CollectionsListView(
                        collectionsState: collectionsState,
                        client: appState.client,
                        builtIn: BuiltInCollection.allCases,
                        elsewhere: [.people: { tab = .people }],
                        canCreate: browseState.canAddToProjects
                    )
                    .navigationTitle("Collections")
                    .navigationDestination(for: BuiltInCollection.self) { collection in
                        switch collection {
                        case .favorites: FavoritesView(appState: appState, browseState: browseState)
                        case .recentlyAdded:
                            // The list Photos has, in another order.
                            DaysPage(
                                appState: appState, title: collection.name, filters: .newestAdded,
                                libraries: PhotosMix.saved().only(of: appState.libraries),
                                said: collection.said, tab: browseState
                            ) {
                                for state in states { state.notice = nil }
                            }
                        case .memories: MemoriesPage(appState: appState)
                        case .people: EmptyView() // a tab of its own: `elsewhere`
                        }
                    }
                    .navigationDestination(for: MemoryDays.self) { days in
                        DaysPage(
                            appState: appState, title: days.year.filter.datesSaid ?? days.year.name,
                            filters: days.year.filter, libraries: days.libraries, leavesOutUndated: true,
                            tab: browseState
                        ) {
                            for state in states { state.notice = nil }
                        }
                    }
                    .navigationDestination(for: CollectionDetailRoute.self) { route in
                        CollectionDetailDestinationView(
                            route: route,
                            collectionsState: collectionsState,
                            browseState: browseState,
                            client: appState.client
                        )
                    }
                }
                .environment(\.photoZoom, zoom(.collections))
                .tabItem {
                    Label("Collections", systemImage: "rectangle.stack.fill")
                }
                .tag(Tab.collections)
            }

            // PeopleView wraps itself in a NavigationStack — don't
            // double-wrap.
            PeopleView(
                peopleState: peopleState,
                browseState: browseState,
                client: appState.client,
                // Naming faces changes something: not in the demo.
                clusterReviewState: appState.isDemo ? nil : clusterReviewState
            )
            .environment(\.photoZoom, zoom(.people))
            .tabItem {
                Label("People", systemImage: "person.2.fill")
            }
            .tag(Tab.people)

            NavigationStack {
                SearchTab(
                    appState: appState,
                    browseState: searchState,
                    peopleState: peopleState,
                    openLibraryId: browseState.selectedLibraryId
                )
            }
            .fullScreenCover(isPresented: lightbox(searchState)) {
                iOSLightboxView(browseState: searchState, client: appState.client)
                    .opensFromCell(searchState.selectedAssetId, in: searchState.scope, zoom: zoom(.search))
            }
            .environment(\.photoZoom, zoom(.search))
            .tabItem {
                Label("Search", systemImage: "magnifyingglass")
            }
            .tag(Tab.search)

            NavigationStack {
                iOSSettingsView(appState: appState, backup: backup)
                    .navigationTitle("Settings")
            }
            .tabItem {
                Label("Settings", systemImage: "gearshape.fill")
            }
            .tag(Tab.settings)
        }
        // What just happened, above the tabs. The lightbox draws its own.
        .overlay(alignment: .bottom) {
            VStack(spacing: 0) {
                ForEach(states, id: \.scope) { state in
                    if state.selectedAssetId == nil { NoticeView(browseState: state) }
                }
            }
            .padding(.bottom, 49) // the tab bar
        }
        // While the app was away, a library may have been deleted, or shared, and the server or the app updated.
        .onChange(of: scenePhase) {
            guard scenePhase == .active else { return }
            Task { await appState.checkVersions() }
            Task { await appState.reloadLibraries() }
        }
        // Moved to the trash in one tab, or put back: in the others too.
        .onChange(of: browseState.trashedIds) { trashed(browseState.trashedIds) }
        .onChange(of: togetherState.trashedIds) { trashed(togetherState.trashedIds) }
        .onChange(of: searchState.trashedIds) { trashed(searchState.trashedIds) }
        // Top-level lightbox so any other tab can open it (People tab's
        // cluster review opens the lightbox to highlight a face for
        // tagging — without this it'd silently set selectedAssetId
        // and nothing would happen). Above the environment below, so it
        // gets it too.
        .fullScreenCover(isPresented: lightbox(browseState)) {
            iOSLightboxView(browseState: browseState, client: appState.client)
                // Opened from whichever tab is in front.
                .opensFromCell(browseState.selectedAssetId, in: browseState.scope, zoom: zoom(tab))
        }
        .environment(\.readsOnly, appState.isDemo)
        .environment(\.cacheBundle, cacheBundle)
        .environment(\.collectionsState, collectionsState)
        .environment(\.searchFiltered) { filters in
            tab = .search
            searchState.show(filteredBy: filters)
        }
        .environmentObject(networkMonitor)
    }

    private var states: [BrowseState] { [browseState, togetherState, searchState] }

    private func trashed(_ ids: Set<String>) {
        for state in states { state.trashed(elsewhere: ids) }
    }

    private func lightbox(_ state: BrowseState) -> Binding<Bool> {
        Binding(
            get: { state.selectedAssetId != nil },
            set: { isPresented in
                if !isPresented {
                    state.closeLightbox()
                }
            }
        )
    }
}

/// Wrapper for the iOS collection-detail navigation destination.
/// Loads the collection's assets via `openCollectionDetail` on appear,
/// and pops the navigation stack when `collectionsState.openCollection`
/// becomes nil — that's how `CollectionsState.deleteCollection` signals
/// "the detail you were looking at is gone, get out". Without this,
/// deleting a collection from CollectionDetailView left a blank detail
/// pane on the navigation stack.
private struct CollectionDetailDestinationView: View {
    let route: CollectionDetailRoute
    @ObservedObject var collectionsState: CollectionsState
    @ObservedObject var browseState: BrowseState
    let client: APIClient?

    @Environment(\.dismiss) private var dismiss

    var body: some View {
        CollectionDetailView(
            collectionsState: collectionsState,
            browseState: browseState,
            client: client
        )
        .task {
            // Mirror what `openCollectionDetail` does on macOS via the
            // sidebar tap — load the collection's assets when the
            // detail screen first appears.
            if let col = collectionsState.collections.first(
                where: { $0.projectId == route.collectionId }
            ) {
                await collectionsState.openCollectionDetail(col)
                browseState.listed(collectionsState.collectionAssets.map(\.assetId))
            }
        }
        .onChange(of: collectionsState.openCollection?.projectId) { _, newId in
            // Delete cleared the open collection — pop back to the list.
            if newId == nil {
                dismiss()
            }
        }
    }
}

private struct SearchFilteredKey: EnvironmentKey {
    static var defaultValue: ((BrowseFilter) -> Void)? { nil }
}

extension EnvironmentValues {
    /// Shows the clips these filters find, in the Search tab: for a detail
    /// tapped in a viewer that was opened from a page that is no search (a
    /// person's, a project's).
    var searchFiltered: ((BrowseFilter) -> Void)? {
        get { self[SearchFilteredKey.self] }
        set { self[SearchFilteredKey.self] = newValue }
    }
}
