import SwiftUI
import LumiverbKit

/// The Photos tab. It opens on photos: the only library's, or all of them
/// together, with a button to open one alone or leave it out (`LibrariesSheet`).
struct PhotosTab: View {
    /// A page opened from the photos. All of them are in one list of pages:
    /// one that opens the next with a rule of its own
    /// (`navigationDestination(isPresented:)`) made SwiftUI lay both out
    /// without end.
    private enum Page: Hashable {
        case library(String)
        case details(String)
        /// Those days, in these libraries (nil: every one).
        case days(YearAround, libraries: [String]?)
    }

    @ObservedObject var appState: iOSAppState
    /// The open library's photos.
    @ObservedObject var browseState: BrowseState
    /// Several libraries' photos together.
    @ObservedObject var togetherState: BrowseState
    /// Carries a page's search, with these words, on to every library.
    let searchAll: (String, BrowseState) -> Void

    @State private var pages: [Page] = []
    /// The search panel of the open library, and of all of them together.
    @State private var isSearchOpen = false
    @State private var isSearchOpenTogether = false
    @State private var mix = PhotosMix.saved()
    @State private var isChoosingLibraries = false

    private var libraries: [Library] { appState.libraries }

    /// The library whose own page is open: the one chosen, or the only one.
    private var openLibraryId: String? {
        if case .library(let id)? = pages.first { return id }
        return libraries.count == 1 ? libraries[0].libraryId : nil
    }

    /// Which libraries are shown together; nil when there aren't several.
    private struct Together: Equatable {
        let all: Set<String>
        let only: [String]?
    }
    private var together: Together? {
        guard libraries.count > 1 else { return nil }
        return Together(all: Set(libraries.map(\.libraryId)), only: mix.only(of: libraries))
    }

    var body: some View {
        NavigationStack(path: $pages) {
            root
                .navigationDestination(for: Page.self, destination: page)
        }
        .onChange(of: openLibraryId, initial: true) {
            guard openLibraryId != browseState.selectedLibraryId else { return }
            isSearchOpen = false
            browseState.selectedLibraryId = openLibraryId
            if openLibraryId != nil { browseState.handleSelectedLibraryChange() }
        }
        .onChange(of: together, initial: true) {
            // With every library left out there's nothing to ask for.
            if let together, together.only != [] { togetherState.list(only: together.only) }
        }
        .onChange(of: mix) { mix.save() }
        .sheet(isPresented: $isChoosingLibraries) {
            LibrariesSheet(appState: appState, mix: $mix) { id in
                isChoosingLibraries = false
                pages = [.library(id)]
            }
        }
        // The lightboxes are presented from MainTabView, so they work from any
        // tab; a page of days has a list, and a lightbox, of its own.
    }

    @ViewBuilder
    private var root: some View {
        if let only = libraries.first, libraries.count == 1 {
            photos(of: only)
        } else if libraries.isEmpty {
            NoLibrariesView(appState: appState)
        } else if mix.shown(of: libraries).isEmpty {
            EveryLibraryLeftOutView(
                appState: appState,
                openLibraries: { isChoosingLibraries = true },
                showAll: { mix.showAll(libraries) }
            )
        } else {
            PhotosPage(
                appState: appState,
                browseState: togetherState,
                libraries: mix.shown(of: libraries),
                leftOut: libraries.count - mix.shown(of: libraries).count,
                isSearchOpen: $isSearchOpenTogether,
                openLibraries: { isChoosingLibraries = true },
                openDays: { pages.append(.days($0, libraries: togetherState.onlyLibraries)) },
                searchAll: together?.only == nil ? nil : { searchAll($0, togetherState) }
            )
        }
    }

    private func photos(of library: Library) -> some View {
        PhotosPage(
            appState: appState,
            browseState: browseState,
            libraries: [library],
            isSearchOpen: $isSearchOpen,
            openDetails: { pages.append(.details(library.libraryId)) },
            openDays: { pages.append(.days($0, libraries: [library.libraryId])) },
            searchAll: libraries.count > 1 ? { searchAll($0, browseState) } : nil
        )
    }

    @ViewBuilder
    private func page(_ page: Page) -> some View {
        switch page {
        case .library(let id):
            if let library = libraries.first(where: { $0.libraryId == id }) {
                photos(of: library)
            } else {
                noLongerHere
            }
        case .details(let id):
            if libraries.contains(where: { $0.libraryId == id }) {
                LibraryDetailsView(appState: appState, libraryId: id) {
                    isSearchOpen = true
                    pages.removeLast()
                }
            } else {
                noLongerHere
            }
        case .days(let year, let libraries):
            DaysPage(appState: appState, year: year, libraries: libraries, tab: togetherState) {
                browseState.notice = nil
                togetherState.notice = nil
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
            Button("Back to Photos") { pages = [] }
        }
    }
}

/// Instead of photos, with every library's switch off.
private struct EveryLibraryLeftOutView: View {
    @ObservedObject var appState: iOSAppState
    let openLibraries: () -> Void
    let showAll: () -> Void

    var body: some View {
        ContentUnavailableView {
            Label("No libraries on", systemImage: "photo.stack")
        } description: {
            Text("Every library is left out of Photos on this iPhone.")
        } actions: {
            Button("Show all libraries", action: showAll)
                .buttonStyle(.borderedProminent)
            Button("Choose libraries", action: openLibraries)
        }
        .navigationTitle("Photos")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar { LibrariesButton(open: openLibraries) }
        .task { await appState.reloadLibraries() } // one shared since is on
    }
}

/// Opens the list of libraries, from the top of Photos.
struct LibrariesButton: ToolbarContent {
    let open: () -> Void

    var body: some ToolbarContent {
        ToolbarItem(placement: .topBarLeading) {
            Button(action: open) {
                // Not a Label: a bar shows only its picture, whatever its style.
                HStack(spacing: 4) {
                    Image(systemName: "photo.stack")
                    Text("Libraries")
                }
                .padding(.horizontal, 4)
            }
            .accessibilityLabel("Libraries")
        }
    }
}

/// Instead of photos, when there's no library: what to do next, for who can add
/// one and for everyone else.
private struct NoLibrariesView: View {
    @ObservedObject var appState: iOSAppState
    /// A library's folder can be chosen on the web page from this phone. A
    /// Mac's Lumiverb lets it be chosen only on that Mac.
    @State private var addsFromHere = true
    @State private var isLooking = false

    private var canAdd: Bool { appState.currentUser?.role == "admin" }

    var body: some View {
        ContentUnavailableView {
            Label(canAdd ? "No libraries yet" : "Nothing shared with you yet", systemImage: "photo.on.rectangle.angled")
        } description: {
            Text(canAdd ? (addsFromHere
                           ? "Choose a folder of photos on the web page. They'll show up here."
                           : "Add a folder of photos on the computer Lumiverb is installed on. They'll show up here.")
                 : "An admin of this server can share a library with you.")
        } actions: {
            if canAdd, addsFromHere, let web = appState.client?.baseURL {
                Link("Open the web page", destination: web)
                    .buttonStyle(.borderedProminent)
            } else {
                Button("Look again") { Task { await look() } }
                    .buttonStyle(.borderedProminent)
                    .disabled(isLooking)
            }
            if canAdd {
                Link("How libraries work", destination: URL(string: "https://docs.lumiverb.io/libraries.html")!)
            }
        }
        .navigationTitle("Photos")
        .navigationBarTitleDisplayMode(.inline)
        .task {
            if canAdd, let settings: AccountSettings = try? await appState.client?.get("/v1/tenant/settings") {
                addsFromHere = settings.libraryFoldersHere ?? true
            }
            // Added on a computer while this phone waits.
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(15))
                await appState.reloadLibraries()
            }
        }
    }

    private func look() async {
        isLooking = true
        await appState.reloadLibraries()
        isLooking = false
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
