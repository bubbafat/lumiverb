import SwiftUI
import LumiverbKit

/// What was taken around this day of the year in one earlier year, opened from
/// Memories (`MemoriesPage`). A list, and a lightbox, of its own, so the page
/// it was opened from stays where it was.
struct DaysPage: View {
    @ObservedObject var appState: iOSAppState
    let year: YearAround
    let libraries: [String]?
    /// One of the tabs' lists: what's moved to the trash here goes from all of
    /// theirs, and the other way round.
    @ObservedObject var tab: BrowseState
    /// The tabs' notices are drawn where this page's are: over them, with an
    /// Undo for something else.
    let hideOlderNotices: () -> Void

    @StateObject private var browseState: BrowseState
    @Environment(\.readsOnly) private var readsOnly
    /// The tab's, for this page's own cells: the photos under this page are
    /// still there, and some of them may be these.
    @Environment(\.photoZoom) private var tabZoom
    private var zoom: PhotoZoom? {
        tabZoom.map { PhotoZoom(space: $0.space, scope: $0.scope + "/days") }
    }

    init(appState: iOSAppState, year: YearAround, libraries: [String]?, tab: BrowseState, hideOlderNotices: @escaping () -> Void) {
        self.appState = appState
        self.year = year
        self.libraries = libraries
        self.tab = tab
        self.hideOlderNotices = hideOlderNotices
        _browseState = StateObject(wrappedValue: BrowseState(
            appContext: iOSBrowseAppContext(appState: appState), scope: .librariesTogether))
    }

    var body: some View {
        VStack(spacing: 0) {
            SelectionToolbarView(browseState: browseState, client: appState.client)
            photos
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .environment(\.photoZoom, zoom)
        }
        .navigationTitle(year.filter.datesSaid ?? year.name)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            // Nothing in the demo can be done with what's selected.
            if !readsOnly {
                Button("Select") { browseState.startSelecting() }
                    .disabled(browseState.assets.isEmpty || browseState.isSelecting)
            }
        }
        .task {
            guard browseState.assets.isEmpty else { return } // back from the lightbox
            browseState.leavesOutUndated = true
            browseState.list(only: libraries, filters: year.filter)
        }
        .overlay(alignment: .bottom) {
            if browseState.selectedAssetId == nil { NoticeView(browseState: browseState) }
        }
        .onChange(of: tab.trashedIds, initial: true) { browseState.trashed(elsewhere: tab.trashedIds) }
        .onChange(of: browseState.notice) {
            if browseState.notice != nil { hideOlderNotices() }
        }
        .onChange(of: browseState.trashedIds) { tab.trashed(elsewhere: browseState.trashedIds) }
        .fullScreenCover(isPresented: Binding(
            get: { browseState.selectedAssetId != nil }, set: { if !$0 { browseState.closeLightbox() } }
        )) {
            iOSLightboxView(browseState: browseState, client: appState.client)
                .opensFromCell(browseState.selectedAssetId, in: browseState.scope, zoom: zoom)
        }
    }

    @ViewBuilder
    private var photos: some View {
        if !browseState.assets.isEmpty {
            MediaGridView(browseState: browseState, client: appState.client) { EmptyView() }
                .refreshable { await browseState.refreshCurrent() }
        } else if let problem = browseState.libraryChangeError {
            ContentUnavailableView {
                Label("Couldn't load the photos", systemImage: "wifi.exclamationmark")
            } description: {
                Text(problem)
            } actions: {
                Button("Try again") { Task { await browseState.refreshCurrent() } }
            }
        } else if browseState.hasMoreAssets {
            WaitingView()
        } else {
            ContentUnavailableView("Nothing left here", systemImage: "photo.on.rectangle")
        }
    }
}
