import SwiftUI
import LumiverbKit

/// A list of photos that one of the app's own collections opens: what Photos
/// lists, with other filters or in another order. A year of Memories
/// (`MemoriesPage`) and Recently Added are both this page. A list, and a
/// lightbox, of its own, so the page it was opened from stays where it was.
struct DaysPage: View {
    @ObservedObject var appState: iOSAppState
    let title: String
    let filters: BrowseFilter
    /// The libraries listed; nil: every one. None: nothing is asked for.
    let libraries: [String]?
    /// For a list that ends in the clips with no date, to end before them.
    let leavesOutUndated: Bool
    /// One line above the photos on what they are.
    let said: String?
    /// One of the tabs' lists: what's moved to the trash here goes from all of
    /// theirs, and the other way round.
    @ObservedObject var tab: BrowseState
    /// The tabs' notices are drawn where this page's are: over them, with an
    /// Undo for something else.
    let hideOlderNotices: () -> Void

    @StateObject private var browseState: BrowseState
    /// What the list was last asked for: back from the lightbox, it is as it was.
    @State private var asked: Asked?
    private struct Asked: Equatable { let libraries: [String]? }
    @Environment(\.readsOnly) private var readsOnly
    /// The tab's, for this page's own cells: the photos under this page are
    /// still there, and some of them may be these.
    @Environment(\.photoZoom) private var tabZoom
    private var zoom: PhotoZoom? {
        tabZoom.map { PhotoZoom(space: $0.space, scope: $0.scope + "/days") }
    }

    init(
        appState: iOSAppState, title: String, filters: BrowseFilter, libraries: [String]?,
        leavesOutUndated: Bool = false, said: String? = nil,
        tab: BrowseState, hideOlderNotices: @escaping () -> Void
    ) {
        self.appState = appState
        self.title = title
        self.filters = filters
        self.libraries = libraries
        self.leavesOutUndated = leavesOutUndated
        self.said = said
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
        .navigationTitle(title)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            // Nothing in the demo can be done with what's selected.
            if !readsOnly {
                Button("Select") { browseState.startSelecting() }
                    .disabled(browseState.assets.isEmpty || browseState.isSelecting || libraries == [])
            }
        }
        .task(id: libraries) {
            let now = Asked(libraries: libraries)
            guard asked != now else { return } // back from the lightbox
            asked = now
            guard libraries != [] else { return }
            browseState.leavesOutUndated = leavesOutUndated
            browseState.list(only: libraries, filters: filters)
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
        if libraries == [] {
            ContentUnavailableView(
                "No photos yet", systemImage: "photo.on.rectangle.angled",
                description: Text("No library is shown in Photos. Turn one on under Libraries in the Photos tab."))
        } else if !browseState.assets.isEmpty {
            MediaGridView(browseState: browseState, client: appState.client) { EmptyView() }
                .environment(\.gridHeader, said.map { said in
                    AnyView(Text(said)
                        .font(.subheadline)
                        .foregroundColor(.secondary)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.horizontal, 8))
                })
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
            ContentUnavailableView("Nothing here", systemImage: "photo.on.rectangle")
        }
    }
}
