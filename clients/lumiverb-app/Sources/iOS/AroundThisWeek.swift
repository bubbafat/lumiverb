import SwiftUI
import LumiverbKit

/// Above the photos: a card for each earlier year with something around this
/// day, which opens those days (`DaysPage`).
struct AroundThisWeek: View {
    let years: [YearAround]
    let client: APIClient?
    let open: (YearAround) -> Void

    /// Bigger for bigger text, so the words fit.
    @ScaledMetric(relativeTo: .headline) private var width = 122.0

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Around this week")
                .font(.headline)
                .padding(.horizontal, 8)
                .accessibilityAddTraits(.isHeader)
            ScrollView(.horizontal, showsIndicators: false) {
                LazyHStack(spacing: 8) {
                    ForEach(years) { year in
                        Button { open(year) } label: { card(year) }
                            .buttonStyle(.plain)
                            .accessibilityElement(children: .ignore)
                            .accessibilityLabel("\(year.name), \(year.said)")
                            .accessibilityAddTraits(.isButton)
                    }
                }
                .padding(.horizontal, 8)
            }
            .frame(height: min(width, 200) * 1.3)
        }
        .padding(.vertical, 8)
    }

    private func card(_ year: YearAround) -> some View {
        let width = min(width, 200)
        return Theme.placeholder
            .frame(width: width, height: width * 1.3)
            .overlay { AuthenticatedImageView(assetId: year.coverAssetId, client: client, type: .thumbnail) }
            .overlay {
                LinearGradient(colors: [.clear, .black.opacity(0.75)], startPoint: .center, endPoint: .bottom)
            }
            .overlay(alignment: .bottomLeading) {
                VStack(alignment: .leading, spacing: 0) {
                    Text(year.name).font(.headline)
                    Text(year.said).font(.caption)
                }
                .foregroundColor(.white)
                .lineLimit(2)
                .minimumScaleFactor(0.7)
                .padding(10)
            }
            .clipShape(RoundedRectangle(cornerRadius: 16))
            .contentShape(RoundedRectangle(cornerRadius: 16))
    }
}

/// What was taken around this day of the year in one earlier year. A list, and
/// a lightbox, of its own, so the photos it was opened from stay where they were.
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
