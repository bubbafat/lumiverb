import Combine
import SwiftUI

/// View mode for the content area.
public enum BrowseMode: Equatable, Sendable {
    case library         // browsing a library's assets
    case search          // showing search results
    case similar(String) // showing similar assets to the given asset ID
}

/// What a `BrowseState` lists and searches.
public enum BrowseScope: Sendable {
    /// The open library's clips; a search covers every library (the Mac app).
    case libraryButSearchesAll
    /// The open library, searches too (a library's page on the iPhone).
    case openLibrary
    /// Several libraries as one list, searches too (the iPhone's Photos tab
    /// with more than one): `list(only:)` says which.
    case librariesTogether
    /// Every library the person sees; none is open (the iPhone's Search tab).
    case everyLibrary
}

/// Observable state for the browse window.
@MainActor
public class BrowseState: ObservableObject {
    public let appContext: any BrowseAppContext
    public let scope: BrowseScope

    // MARK: - Library selection

    /// ⚠️  Do NOT put a `didSet` that does heavy work on this property.
    ///
    /// `List(selection: $browseState.selectedLibraryId)` invokes this
    /// setter synchronously from inside SwiftUI's click-dispatch code
    /// path. Anything the setter runs blocks the List from dequeueing
    /// the *next* click — which is what caused the "I clicked but
    /// nothing happened" UI lock we used to have here.
    ///
    /// The persistence write + reset cascade is now triggered by a
    /// `.onChange(of: browseState.selectedLibraryId)` handler in
    /// `BrowseWindow`, which runs one tick later and off the binding
    /// write code path. See `BrowseState.handleSelectedLibraryChange()`.
    @Published public var selectedLibraryId: String?

    /// For `.librariesTogether`: the ones it lists and searches. Nil: every
    /// one the person sees.
    @Published public private(set) var onlyLibraries: [String]?

    /// What's listed goes by when it was taken alone: a file with no date of
    /// its own is left out, where a `date:` filter finds it by its last change.
    public var leavesOutUndated = false

    /// One-shot scroll command sent from keyboard handlers in
    /// `BrowseWindow` to the active grid view. The grid view observes
    /// this via `.onChange` and forwards it to the underlying
    /// `NSScrollView` (introspected via `NSScrollViewIntrospector`).
    ///
    /// AppKit handles the actual scrolling with native pageUp/pageDown
    /// semantics — much simpler and more reliable than the SwiftUI
    /// `ScrollViewProxy.scrollTo` route, which has fatal lazy-render
    /// gotchas (verified empirically: backward scrolls into disposed
    /// `LazyVStack` cells silently no-op).
    @Published public var pendingScrollCommand: ScrollCommandToken?

    public func sendScrollCommand(_ command: ScrollCommand) {
        pendingScrollCommand = ScrollCommandToken(command: command)
    }

    /// True while `resetAndLoad()` is in the middle of clearing state,
    /// so that the didSets on `selectedPath` and `filters` below don't
    /// spawn their own `reloadAssets()` Tasks — the reset already fires
    /// a single `loadNextPage()` once clearing is done.
    private var isResetting = false

    // MARK: - Directory tree

    @Published public var directories: [DirectoryNode] = []
    @Published public var expandedPaths: Set<String> = []
    @Published public var childDirectories: [String: [DirectoryNode]] = [:]
    @Published public var selectedPath: String? {
        didSet {
            if selectedPath != oldValue && !isResetting {
                reloadAssets()
            }
        }
    }

    // MARK: - Filters

    @Published public var filters = BrowseFilter() {
        didSet {
            if filters != oldValue && !isResetting {
                // Dispatch the reload based on the current mode. Without
                // this, toggling the media-type picker (or any filter)
                // while looking at search results would silently kick
                // off a library page reload — the search results would
                // still show the old filter state because performSearch
                // never re-ran. Same for similarity mode.
                switch mode {
                case .library:
                    reloadAssets()
                case .search:
                    Task { await executeSearch() }
                case .similar(let sourceId):
                    Task { await findSimilar(assetId: sourceId) }
                }
            }
        }
    }

    // MARK: - Person search suggestions

    @Published public var personSuggestions: [PersonItem] = []
    private var personSearchTask: Task<Void, Never>?

    // MARK: - Asset grid

    @Published public var assets: [AssetPageItem] = []
    @Published public var isLoadingAssets = false
    @Published public var hasMoreAssets = true
    private var nextCursor: String?
    /// Goes up when the list starts over (another library, a filter): an
    /// answer asked for before that is dropped.
    public private(set) var listing = 0
    /// The same for searches: the last one asked for is the one shown.
    private var searching = 0

    /// True from the moment the user clicks a new library until the
    /// first page of that library's assets has come back (or failed).
    /// Distinct from `isLoadingAssets` (which tracks any page load,
    /// including infinite-scroll) — this is specifically the "context
    /// switch" phase. The content area shows a full-size overlay so
    /// the user gets immediate feedback that the click was registered
    /// even if the rest of the main thread is momentarily busy doing
    /// reconciliation work.
    @Published public var isChangingLibrary = false

    /// Error raised by the first-page load during a library switch.
    /// Non-nil while the overlay is in its error state; cleared on
    /// retry or when the user picks a different library.
    @Published public var libraryChangeError: String?

    /// Previous library id, captured before a switch, so "Back" in the
    /// error overlay can revert to a known-good library rather than
    /// stranding the user on a dead selection.
    private var previousLibraryId: String?

    /// Timeout for the first-page load during a library switch. Shorter
    /// than URLSession's 60s default because the user needs a faster
    /// "server is unreachable" signal than a browse session normally
    /// demands — 60 seconds of overlay on an offline server is awful.
    private let firstPageTimeoutSeconds: TimeInterval = 10

    /// In-flight asset load Task. Cancelled on library change so the new
    /// library's load isn't blocked by the old library's slow network
    /// request. Without this, clicking a new library during a load would
    /// hit the `!isLoadingAssets` guard in `loadNextPage` and silently
    /// no-op — the user sees a blank grid until the *previous* library's
    /// request returns (the "20+ seconds locked" bug).
    private var currentLoadTask: Task<Void, Never>?

    // MARK: - Search

    @Published public var searchQuery = ""
    /// The search query that was committed (submitted). Survives the
    /// searchable field clearing on ESC. The chiclet and API calls use
    /// this, not searchQuery (which is the live field text).
    @Published public var committedSearchQuery = ""
    @Published public var searchResults: [SearchHit] = []
    @Published public var searchTotal = 0
    @Published public var isSearching = false

    // MARK: - Similarity

    @Published public var similarResults: [SimilarHit] = []
    @Published public var similarTotal = 0
    @Published public var isFindingSimilar = false
    @Published public var similarSourceId: String?

    // MARK: - Selection

    /// Multi-select set of asset IDs. Empty when not in select mode.
    @Published public var selectedAssetIds: Set<String> = []
    /// When true, taps toggle selection instead of opening the lightbox.
    @Published public var isSelecting = false
    /// The last individually toggled asset ID, used for shift-click range select.
    public var lastToggledAssetId: String?
    /// Date keys (YYYY-MM-DD) with active group selections. Assets arriving
    /// after a date-select click are auto-added if their date is in this set.
    private var selectedDateKeys: Set<String> = []
    /// The rest of a chosen day is still being listed: what acts on the
    /// selection waits, or it would act on part of the day.
    public var isCompletingSelection: Bool { daysAskedFor > 0 }
    @Published private var daysAskedFor = 0

    /// Toggle a single asset's selection. Enters select mode if not already.
    public func toggleSelection(assetId: String) {
        if !isSelecting { isSelecting = true }
        if selectedAssetIds.contains(assetId) {
            selectedAssetIds.remove(assetId)
        } else {
            selectedAssetIds.insert(assetId)
        }
        lastToggledAssetId = assetId
        if selectedAssetIds.isEmpty { isSelecting = false }
    }

    /// The days chosen in another list than this one's own, with all of each:
    /// part of it may not be listed.
    private var chosenElsewhere: [String: Set<String>] = [:]

    /// All of a day is chosen, given what's listed of it.
    func hasChosen(_ listed: [String], day: String?, isWhole: Bool) -> Bool {
        guard !listed.isEmpty, Set(listed).isSubset(of: selectedAssetIds) else { return false }
        return isWhole || day.map { chosenElsewhere[$0] != nil } == true
    }

    /// Toggle a day of another list than this one's own (a project's, a
    /// person's). When it isn't all listed, the day is asked for: `list` is the
    /// filter that finds that list's clips.
    public func selectDay(_ listed: [String], day: String?, isWhole: Bool, of list: LeafFilter) {
        if hasChosen(listed, day: day, isWhole: isWhole) {
            let rest = day.flatMap { chosenElsewhere.removeValue(forKey: $0) } ?? []
            selectedAssetIds.subtract(rest.union(listed))
            if selectedAssetIds.isEmpty { clearSelection() }
            return
        }
        isSelecting = true
        selectedAssetIds.formUnion(listed)
        if isWhole { return }
        guard let day else { return notice = Self.partOfTheDay } // those with no date can't be asked for
        chosenElsewhere[day] = Set(listed)
        daysAskedFor += 1
        Task {
            defer { daysAskedFor -= 1 }
            let all = try? await clips(of: list, on: day)
            // It was let go of, or its page left, in the meantime.
            guard chosenElsewhere[day] != nil else { return }
            if let all {
                chosenElsewhere[day]?.formUnion(all)
                selectedAssetIds.formUnion(all)
            } else {
                chosenElsewhere[day] = nil
                notice = Self.partOfTheDay
            }
        }
    }

    private static let partOfTheDay = Notice(
        "Couldn't load the rest of that day. Only the photos already loaded are selected.", isProblem: true)

    /// The clips a filter finds that were taken on a day.
    private func clips(of list: LeafFilter, on day: String) async throws -> Set<String> {
        guard let client else { throw APIError.noToken }
        var found: Set<String> = []
        var after: String?
        repeat {
            var asked = [list, LeafFilter(type: "date", value: "\(day),\(day)")]
                .map { URLQueryItem(name: "f", value: "\($0.type):\($0.value)") }
            asked.append(URLQueryItem(name: "limit", value: "500"))
            if let after { asked.append(URLQueryItem(name: "after", value: after)) }
            let page: QueryResponse = try await client.get("/v1/query", queryItems: asked)
            // The filter goes by the file's own date for one with no other.
            found.formUnion(page.items.filter { $0.takenAt?.hasPrefix(day) == true }.map(\.assetId))
            after = page.nextCursor
        } while after != nil
        return found
    }

    /// Toggle all assets in a date group of this list. Tracks the date key so
    /// that assets arriving later (from page completion) are auto-selected; nil
    /// for a day of another list, whose rest never comes here.
    public func selectGroup(_ assetIds: [String], dateISO: String?) {
        if !isSelecting { isSelecting = true }
        let groupSet = Set(assetIds)
        // What's listed may have been chosen one by one: the rest wasn't.
        let isPart = dateISO.map { $0 == dayStillLoading && !selectedDateKeys.contains($0) } ?? false
        if groupSet.isSubset(of: selectedAssetIds), !isPart {
            // Deselect
            selectedAssetIds.subtract(groupSet)
            if let key = dateISO { selectedDateKeys.remove(key) }
        } else {
            // Select
            selectedAssetIds.formUnion(groupSet)
            if let key = dateISO {
                selectedDateKeys.insert(key)
                if key == dayStillLoading { Task { await completeDay(key) } }
            }
        }
        if selectedAssetIds.isEmpty { clearSelection() }
    }

    /// The day the list ends in ("" among those with no date), while there's
    /// more to list: the rest of it may still come, so its count isn't known.
    /// Nil when every day is whole.
    public var dayStillLoading: String? {
        guard mode == .library, hasMoreAssets, let last = assets.last else { return nil }
        return dateKey(for: last)
    }

    /// List the rest of a day that was chosen whole, so all of it is.
    func completeDay(_ key: String) async {
        guard !isCompletingSelection else { return }
        daysAskedFor += 1
        defer { daysAskedFor -= 1 }
        await listOn { dayStillLoading == key && selectedDateKeys.contains(key) }
        if dayStillLoading == key, selectedDateKeys.contains(key) {
            selectedDateKeys.remove(key)
            notice = Self.partOfTheDay
        }
    }

    /// List on while that's wanted: to the end, or until a page doesn't come.
    func listOn(while isWanted: () -> Bool) async {
        while hasMoreAssets, !Task.isCancelled, isWanted() {
            if isLoadingAssets { // a page the grid asked for
                try? await Task.sleep(for: .milliseconds(50))
                continue
            }
            let before = nextCursor
            await loadNextPage(limit: 500)
            if nextCursor == before, hasMoreAssets { return }
        }
    }

    // MARK: - Jumping to a day

    /// Where the list's days are along the edge its handle moves on. Nil: no
    /// handle, as there's nothing to jump between, or it isn't by day.
    @Published public private(set) var rail: DaysRail?

    /// Ask how many clips each day of the list has, for its handle. A list in
    /// another order has none.
    public func loadRail() async {
        guard let client, listsSomething, mode == .library,
              filters.sortField == "taken_at", filters.sortDirection == "desc" else { return }
        struct Days: Decodable { let days: [DaysRail.Day] }
        let mine = listing
        let found: Days? = try? await client.get(
            "/v1/query/days", queryItems: filters.queryItems(libraryId: librariesListed, pathPrefix: selectedPath))
        // Without an answer there's no handle; the list is as it was.
        if listing == mine, let found { rail = DaysRail(found.days) }
    }

    /// The day (YYYY-MM-DD) is listed to its end, if it has any.
    func hasListed(_ day: String) -> Bool {
        !hasMoreAssets || (assets.last.map { dateKey(for: $0) } ?? day) < day
    }

    /// Called after new assets are appended. Auto-selects any that belong
    /// to a date group the user has already selected.
    private func autoSelectNewAssets(_ newAssets: [AssetPageItem]) {
        guard !selectedDateKeys.isEmpty else { return }
        for asset in newAssets {
            if selectedDateKeys.contains(dateKey(for: asset)) {
                selectedAssetIds.insert(asset.assetId)
            }
        }
    }

    /// Select all currently displayed assets.
    public func selectAll() {
        isSelecting = true
        selectedAssetIds = Set(inSight(assets, id: \.assetId).map(\.assetId))
    }

    /// The days what's selected was taken, as a person says them: "Dec 19 – 21,
    /// 2026". Nil when it isn't listed here with a date.
    public var daysOfSelected: String? {
        mode == .search
            ? daysOfSelected(in: searchResults, id: \.assetId, takenAt: \.takenAt)
            : daysOfSelected(in: assets, id: \.assetId, takenAt: \.takenAt)
    }

    /// The same for a page with a list of its own, as a project's.
    func daysOfSelected<Clip>(in listed: [Clip], id: (Clip) -> String, takenAt: (Clip) -> String?) -> String? {
        let days = listed.filter { selectedAssetIds.contains(id($0)) }.compactMap { takenAt($0)?.prefix(10) }
            .map(String.init)
        var between = BrowseFilter()
        between.dateFrom = days.min()
        between.dateTo = days.max()
        return between.datesSaid
    }

    /// The library's address with what's listed now: the words, the filters
    /// and the folder. Nil with no library.
    public var linkToList: URL? {
        guard let client, let libraryId = selectedLibraryId else { return nil }
        return ClipLink.library(
            server: client.baseURL, libraryId: libraryId,
            filters: filters.toLeafFilters(searchQuery: wordsSearched),
            folder: selectedPath, sort: filters.sortField, direction: filters.sortDirection)
    }

    /// Start choosing, with nothing chosen yet (Select photos).
    public func startSelecting() {
        clearSelection()
        isSelecting = true
    }

    /// Exit select mode and clear the selection.
    public func clearSelection() {
        selectedAssetIds.removeAll()
        selectedDateKeys.removeAll()
        chosenElsewhere.removeAll()
        isSelecting = false
        lastToggledAssetId = nil
    }

    /// Range-select from `lastToggledAssetId` to `targetId` within the
    /// current asset list. Used for shift-click.
    public func rangeSelect(to targetId: String) {
        guard let fromId = lastToggledAssetId else {
            toggleSelection(assetId: targetId)
            return
        }
        let ids = inSight(assets, id: \.assetId).map(\.assetId)
        guard let fromIdx = ids.firstIndex(of: fromId),
              let toIdx = ids.firstIndex(of: targetId) else {
            toggleSelection(assetId: targetId)
            return
        }
        let range = min(fromIdx, toIdx)...max(fromIdx, toIdx)
        if !isSelecting { isSelecting = true }
        for i in range {
            selectedAssetIds.insert(ids[i])
        }
    }

    // MARK: - Lightbox

    /// The open clip. What is known of it follows it, wherever it is set.
    @Published public var selectedAssetId: String? {
        didSet {
            guard selectedAssetId != oldValue else { return }
            if let id = selectedAssetId {
                clipDetail.ask(id, known: learnedDetails[id])
                clipRating.ask(id, known: learnedRatings[id])
            } else {
                // The viewer closed: what it learned goes with it. Stars and
                // hearts are changed from the grid too, so they don't keep.
                aheadTask?.cancel()
                aheadTask = nil
                clipDetail.clear()
                clipRating.clear()
                learnedDetails = [:]
                learnedRatings = [:]
                savedRatings = [:]
                ratingChanges = [:]
            }
        }
    }

    /// What is known of the open clip (`Loaded`): its details, and its stars
    /// and heart. A bar draws from `shown`, which is the clip before's until
    /// this one's come, so its buttons keep their places through a swipe.
    /// Whatever acts on the clip reads `value`, as `assetDetail` does.
    @Published public private(set) var clipDetail = Loaded<String, AssetDetail>()
    @Published public private(set) var clipRating = Loaded<String, Rating>()

    /// What the viewer has learned of clips since it opened. A clip seen
    /// already, or one a swipe leads to (asked for ahead, as its picture
    /// is), is known the moment it is on screen. It is asked for again
    /// then all the same, and the fresh answer replaces this one.
    private var learnedDetails: [String: AssetDetail] = [:]
    private var learnedRatings: [String: Rating] = [:]
    /// The stars and hearts the server last gave, without the taps it hasn't
    /// answered: what a tap that couldn't be saved goes back to.
    private var savedRatings: [String: Rating] = [:]
    /// What has been done to a clip's stars and heart from here: taps, the
    /// saves of them still under way, and both counted together with saves
    /// answered. A lookup sent before any of that, or answered while a save
    /// is under way, may be older than what's on screen: it isn't shown, or
    /// a heart just tapped would go out and come back.
    private struct RatingChanges {
        var taps = 0
        var saving = 0
        var all = 0
    }
    private var ratingChanges: [String: RatingChanges] = [:]
    /// What to send a lookup with (`learn(lookedUp:of:asked:)`).
    var ratingsAsked: [String: Int] { ratingChanges.mapValues(\.all) }
    /// The asking ahead that is under way, and the load the last swipe
    /// started. Tests wait on them.
    private(set) var aheadTask: Task<Void, Never>?
    private(set) var turnTask: Task<Void, Never>?

    /// The open clip's details: nil until they are here.
    public var assetDetail: AssetDetail? {
        get { clipDetail.value }
        set {
            if let newValue { clipDetail.ask(newValue.assetId, known: newValue) } else { clipDetail.clear() }
        }
    }

    /// The open clip's details are on their way.
    public var isLoadingDetail: Bool { clipDetail.isWaiting }

    /// The open clip's stars and heart, to draw. Setting it is a tap on a
    /// star or the heart: shown at once, and saved by `updateCurrentRating`.
    /// Not before its own are here (`knowsRating`): what's drawn until then
    /// is the clip before's, and a tap would change this one by that.
    public var currentRating: Rating {
        get { clipRating.shown ?? .empty }
        set {
            guard let id = selectedAssetId, knowsRating else { return }
            ratingChanges[id, default: RatingChanges()].taps += 1
            ratingChanges[id, default: RatingChanges()].all += 1
            learnedRatings[id] = newValue
            clipRating.ask(id, known: newValue)
        }
    }

    /// The open clip's own stars and heart are here, so a tap changes what
    /// the person is looking at.
    public var knowsRating: Bool { clipRating.value != nil }

    /// When set, the lightbox prev/next chevrons (and arrow-key navigation)
    /// iterate this list instead of `displayedAssetIds`'s normal mode-based
    /// list. Used by the People view's `PersonDetailView` so opening a
    /// face lets the user step through that person's other photos rather
    /// than the (likely empty) library grid behind them. Cleared by
    /// `closeLightbox()`.
    @Published public var displayedAssetIdsOverride: [String]?

    /// What would list those clips in a search, where something would: a
    /// person's page is that person, Favorites is favorites. A project's has
    /// nothing. A detail tapped in the viewer narrows from here
    /// (`narrowFromViewer`). Set with the list; gone with the viewer.
    public var overrideAsFilter: BrowseFilter?

    /// The open clip's address in the web app, for Share. Nil until its
    /// details are here, which say what library it's in.
    public var openClipLink: URL? {
        guard let client, let detail = assetDetail, detail.assetId == selectedAssetId else { return nil }
        return ClipLink.url(server: client.baseURL, assetId: detail.assetId, libraryId: detail.libraryId)
    }

    /// Parallel to ``displayedAssetIdsOverride``: the face_id to highlight
    /// on the asset at the same index in that list. Used by the cluster
    /// review so navigating left/right in the lightbox doesn't just walk
    /// asset to asset — it walks *face to face*, with the cluster's face
    /// for each asset highlighted in turn. Without this, only the first
    /// face the user clicked into got the red border + auto-open popover;
    /// every subsequent navigation arrived at a photo with no clickable
    /// hit target and the user had to manually find the right face.
    ///
    /// `nil` outside the cluster review handoff. Cleared by `closeLightbox()`.
    @Published public var displayedFaceIdsOverride: [String]?

    /// When set, the lightbox should:
    /// 1. Force the face overlay on (as if the user pressed `d`)
    /// 2. Auto-open the assign popover on this specific face
    ///
    /// Used by the cluster review (`ClusterCardView`) to give the user
    /// a per-face escape hatch out of "name the whole cluster" — they
    /// can drill into a single face, assign it, and the cluster cache
    /// recomputes on the next refresh leaving the rest of the cluster
    /// behind. Without this, the only path to per-face assignment was
    /// to dismiss the cluster and tag faces from normal browse, which
    /// is much slower.
    ///
    /// Re-set by `navigateLightbox` from `displayedFaceIdsOverride` when
    /// the user steps to the next/prev cluster asset. Cleared by
    /// `closeLightbox()`.
    @Published public var pendingHighlightFaceId: String?

    /// Play a video from a moment (a person seen there: People, cluster
    /// review, the lightbox's People list). The lightbox's player seeks
    /// there once it can, for this asset only; a new request each time
    /// (its id), so the same moment asked again plays again. Cleared by
    /// `closeLightbox()`.
    @Published public var videoStart: VideoStart?

    /// Open a clip in the lightbox; a video at a moment, when given.
    public func openClip(assetId: String, startSeconds: Double? = nil) async {
        videoStart = startSeconds.map { VideoStart(assetId: assetId, seconds: $0) }
        await loadAssetDetail(assetId: assetId)
    }

    // MARK: - Trash (BrowseState+Trash.swift)

    /// Moved to the trash from here and not put back. The lists on screen
    /// load separately, so each keeps such a clip until its next load:
    /// they all leave these out (`inSight`), and next and previous do too.
    @Published public internal(set) var trashedIds: Set<String> = []

    /// The projects the open clip is in, waiting for a yes to trash it.
    @Published public var trashAsk: ProjectUsage?

    @Published public internal(set) var isTrashing = false

    /// What just happened, until it's dismissed or its time is up.
    @Published public var notice: Notice?

    // MARK: - Mode

    @Published public var mode: BrowseMode = .library

    // MARK: - Error

    @Published public var error: String?

    // MARK: - Grid selection (for keyboard nav)

    @Published public var focusedIndex: Int = 0

    public init(appContext: any BrowseAppContext, scope: BrowseScope = .libraryButSearchesAll) {
        self.appContext = appContext
        self.scope = scope
    }

    public var client: APIClient? { appContext.client }

    /// Root path of the currently selected library, if any.
    public var selectedLibraryRootPath: String? {
        guard let id = selectedLibraryId else { return nil }
        return appContext.libraries.first { $0.libraryId == id }?.rootPath
    }

    /// The list of asset IDs currently displayed (varies by mode). When
    /// `displayedAssetIdsOverride` is set, that list wins — the People
    /// view installs it before opening the lightbox so prev/next walks
    /// the person's faces rather than the underlying library mode's
    /// (potentially empty) list.
    var displayedAssetIds: [String] {
        if let displayedAssetIdsOverride { return inSight(displayedAssetIdsOverride, id: { $0 }) }
        switch mode {
        case .library:
            return inSight(assets, id: \.assetId).map(\.assetId)
        case .search:
            return inSight(searchResults, id: \.assetId).map(\.assetId)
        case .similar:
            return inSight(similarResults, id: \.assetId).map(\.assetId)
        }
    }

    /// `displayedFaceIdsOverride` without the faces of trashed clips, so
    /// each still sits beside its clip in `displayedAssetIds`.
    private var displayedFaceIds: [String]? {
        guard let faces = displayedFaceIdsOverride, let clips = displayedAssetIdsOverride else { return nil }
        return inSight(Array(zip(clips, faces)), id: { $0.0 }).map(\.1)
    }

    /// Total count of items in current view.
    var displayedCount: Int { displayedAssetIds.count }

    // MARK: - Load assets

    /// Called by BrowseWindow on `.onChange(of: selectedLibraryId)` — NOT
    /// from a didSet, so that the List's click dispatch code path is not
    /// blocked on reset work.
    public func handleSelectedLibraryChange() {
        UserDefaults.standard.set(selectedLibraryId, forKey: "lastLibraryId")
        // Capture the outgoing library id BEFORE clearing error state so
        // the overlay's "Back" button can restore a known-good selection
        // if the new library's first-page load fails.
        if libraryChangeError == nil {
            previousLibraryId = assets.isEmpty ? previousLibraryId : selectedLibraryId
        }
        libraryChangeError = nil
        // Set FIRST, before resetAndLoad runs its state cascade. Without
        // this the overlay appears only after the cascade's render pass,
        // which defeats the purpose of "show something immediately".
        isChangingLibrary = selectedLibraryId != nil
        // What was chosen in one library isn't on screen in the next.
        if scope == .openLibrary { clearSelection() }
        resetAndLoad()
    }

    /// Retry the current library's first-page load after a timeout or
    /// network failure. Called from the overlay's Retry button.
    public func retryLibraryChange() {
        guard selectedLibraryId != nil else { return }
        libraryChangeError = nil
        isChangingLibrary = true
        resetAndLoad()
    }

    /// Revert to the previous library after a failed switch. Called from
    /// the overlay's Back button. If there's no previous library, clears
    /// the selection entirely so the user sees the "Select a library"
    /// empty state instead of a stuck error.
    public func revertLibraryChange() {
        libraryChangeError = nil
        isChangingLibrary = false
        let target = previousLibraryId
        previousLibraryId = nil
        // Cancel any in-flight load from the failed switch so it doesn't
        // land late and clobber the previous library's state.
        currentLoadTask?.cancel()
        currentLoadTask = nil
        selectedLibraryId = target
        // `.onChange(of: selectedLibraryId)` in BrowseWindow will fire
        // `handleSelectedLibraryChange()` if this is a real change —
        // reloading the previous library fresh. If target == current
        // (user already reverted via another path) nothing happens.
    }

    func resetAndLoad() {
        // Cancel the previous load. Without this, a slow network request
        // from the old library holds `isLoadingAssets = true` and blocks
        // the new library's load behind the guard in `loadNextPage`,
        // manifesting as a 20+ second "UI lock" on library switch. The
        // cancelled task's network call throws `CancellationError`;
        // `loadNextPage`'s libraryId-mismatch check below also prevents
        // stale writebacks if the old task's await returns after the
        // reset has already populated new state.
        currentLoadTask?.cancel()
        currentLoadTask = nil
        listing += 1
        searching += 1

        // Guard so selectedPath/filters didSets don't fire their own
        // reloadAssets() Tasks during the clear — we fire exactly one
        // `loadNextPage()` at the end of the reset.
        isResetting = true
        assets = []
        rail = nil
        nextCursor = nil
        hasMoreAssets = true
        // Reset explicitly because the cancelled task may not have
        // reached its `isLoadingAssets = false` epilogue yet.
        isLoadingAssets = false
        error = nil
        mode = .library
        searchQuery = ""
        committedSearchQuery = ""
        searchResults = []
        searchTotal = 0
        isSearching = false
        similarResults = []
        selectedAssetId = nil
        focusedIndex = 0
        selectedPath = nil
        directories = []
        expandedPaths = []
        childDirectories = [:]
        filters = BrowseFilter()
        personSuggestions = []
        isResetting = false

        currentLoadTask = Task { [weak self] in
            guard let self else { return }
            await self.loadRootDirectories()
            await self.loadNextPage()
        }
    }

    /// List these libraries together (nil: every one), with the words and
    /// filters that are on, or with these filters.
    public func list(only libraries: [String]?, filters: BrowseFilter? = nil) {
        if let filters {
            isResetting = true // one list, not one for the filters too
            self.filters = filters
            isResetting = false
        }
        onlyLibraries = libraries
        clearSelection() // some of it may not be listed any more
        if mode == .search {
            Task { await executeSearch() }
        } else {
            reloadAssets()
        }
    }

    /// What the `library:` filter says; nil when the list is every library's.
    private var librariesListed: String? {
        scope == .librariesTogether ? onlyLibraries?.joined(separator: ",") : selectedLibraryId
    }

    /// A page of the list, and where the next begins.
    private func listed(in page: QueryResponse) -> (clips: [AssetPageItem], next: String?) {
        let clips = page.items.map { $0.toPageItem() }
        guard leavesOutUndated, clips.contains(where: { $0.takenAt == nil }) else { return (clips, page.nextCursor) }
        // They come last: nothing with a date follows.
        return (clips.filter { $0.takenAt != nil }, nil)
    }

    /// Async pull-to-refresh entry point. Re-fetches the first page
    /// without going through `loadNextPage` so iOS's `.refreshable`
    /// awaits the actual network call. We can't use `loadNextPage`
    /// here because clearing `assets = []` causes `MediaGridView`'s
    /// infinite-scroll sentinel to re-fire `loadNextPage` on its
    /// own, racing against ours and winning the `isLoadingAssets`
    /// guard. Doing the fetch inline and atomically swapping `assets`
    /// avoids the race entirely.
    public func refreshCurrent() async {
        guard let client, listsSomething else { return }
        // Cancel any in-flight load so its writeback doesn't race ours.
        currentLoadTask?.cancel()
        currentLoadTask = nil
        listing += 1
        let mine = listing
        isLoadingAssets = true
        defer {
            if listing == mine { isLoadingAssets = false }
        }
        do {
            let items = filters.queryItems(
                libraryId: librariesListed,
                pathPrefix: selectedPath,
                after: nil,
                limit: 100
            )
            let response: QueryResponse = try await client.get(
                "/v1/query", queryItems: items
            )
            guard listing == mine else { return }
            let page = listed(in: response)
            // Atomic swap — never empty the array, so the grid sentinel
            // doesn't re-fire mid-refresh.
            assets = page.clips
            listed(page.clips.map(\.assetId))
            nextCursor = page.next
            hasMoreAssets = page.next != nil
            error = nil
            libraryChangeError = nil // a first page that failed has come now
            isChangingLibrary = false
        } catch {
            if (error as NSError).code == NSURLErrorCancelled { return }
            guard listing == mine else { return }
            self.error = "Couldn't load the photos. \(APIError.said(error))"
        }
    }

    /// Reload assets when path filter changes (without resetting directory tree).
    private func reloadAssets() {
        // A page asked for with the filters before these is no longer wanted.
        currentLoadTask?.cancel()
        listing += 1
        isLoadingAssets = false
        assets = []
        rail = nil
        nextCursor = nil
        hasMoreAssets = true
        focusedIndex = 0
        libraryChangeError = nil
        currentLoadTask = Task { await loadNextPage() }
    }

    /// There's a library open, or several together; or, across all of them, a
    /// filter to list by (the Search tab lists nothing until something is
    /// chosen).
    private var listsSomething: Bool {
        switch scope {
        case .everyLibrary: filters.hasActiveFilters
        case .librariesTogether: true
        case .openLibrary, .libraryButSearchesAll: selectedLibraryId != nil
        }
    }

    public func loadNextPage(limit: Int = 100) async {
        // A list that started over before this ran is another load's to fill:
        // this one would only hold it up.
        guard !Task.isCancelled else { return }
        guard let client, listsSomething else { return }
        guard !isLoadingAssets, hasMoreAssets else { return }
        let mine = listing

        // Track whether this is the FIRST page so we know when to clear
        // `isChangingLibrary`. Infinite-scroll pages shouldn't touch it.
        let isFirstPage = nextCursor == nil

        isLoadingAssets = true
        error = nil

        do {
            let items = filters.queryItems(
                libraryId: librariesListed,
                pathPrefix: selectedPath,
                after: nextCursor,
                limit: limit
            )

            // First page of a library switch races against a 10s timeout
            // so the overlay can surface a sensible error instead of
            // sitting on URLSession's 60s default. Infinite-scroll pages
            // use the vanilla client call — no need to time those out.
            let response: QueryResponse
            if isFirstPage {
                let queryForRequest = items
                response = try await Self.loadWithTimeout(
                    seconds: firstPageTimeoutSeconds,
                    operation: { try await client.get("/v1/query", queryItems: queryForRequest) }
                )
            } else {
                response = try await client.get("/v1/query", queryItems: items)
            }

            // Between the await and here, the user may have switched
            // libraries or filters. If they did, the response is for the
            // OLD list and must not be written back — otherwise we'd
            // pollute the new one with stale assets and corrupt its cursor.
            // The cancelled-Task path from `resetAndLoad` usually throws
            // before we get here, but URLSession occasionally completes
            // fast enough that cancellation loses the race.
            guard listing == mine else { return }

            let page = listed(in: response)
            assets.append(contentsOf: page.clips)
            listed(page.clips.map(\.assetId))
            autoSelectNewAssets(page.clips)
            nextCursor = page.next
            hasMoreAssets = page.next != nil
        } catch is CancellationError {
            // Library change cancelled this load — nothing to report. A load
            // the view gave up on isn't under way any more.
            if listing == mine { isLoadingAssets = false }
            return
        } catch {
            // Swallow errors that surface from cancelled URLSession calls
            // (`NSURLErrorCancelled`) the same way as CancellationError.
            if (error as NSError).code == NSURLErrorCancelled {
                if listing == mine { isLoadingAssets = false }
                return
            }
            // Also guard error writeback if the list changed mid-flight.
            if listing != mine { return }

            // First-page failures populate the overlay's error state.
            // Subsequent-page failures go to the regular inline error.
            if isFirstPage {
                libraryChangeError = Self.describeLibraryChangeError(error)
            } else {
                self.error = "Couldn't load more. \(APIError.said(error))"
            }
        }

        // `isLoadingAssets` is reset here for the still-current list. If it
        // started over mid-flight, that already reset it before spawning
        // the new task — don't clobber that.
        if listing == mine {
            isLoadingAssets = false
            // Clear the "changing library" overlay only once the first
            // page's outcome is known, AND only when there's no error —
            // the overlay stays up in error mode until the user retries
            // or backs out. Infinite-scroll pages don't touch the flag.
            if isFirstPage && libraryChangeError == nil {
                isChangingLibrary = false
            }
        }
    }

    // MARK: - Library-change helpers

    /// Race an async operation against a timeout. Used for the first-page
    /// load so the overlay can surface a "server unreachable" error in
    /// seconds instead of waiting on URLSession's 60s default. Captured
    /// as a `@Sendable` closure so the task-group children are isolated
    /// from the @MainActor caller.
    private static func loadWithTimeout<T: Sendable>(
        seconds: TimeInterval,
        operation: @escaping @Sendable () async throws -> T
    ) async throws -> T {
        try await withThrowingTaskGroup(of: T.self) { group in
            group.addTask { try await operation() }
            group.addTask {
                try await Task.sleep(for: .seconds(seconds))
                throw LibraryChangeTimeoutError()
            }
            // `group.next()` returns whichever task finishes first. If
            // that's the operation, we cancel the timer and return. If
            // it's the timer, it throws LibraryChangeTimeoutError and
            // the remaining operation task is cancelled by `cancelAll`.
            guard let first = try await group.next() else {
                throw LibraryChangeTimeoutError()
            }
            group.cancelAll()
            return first
        }
    }

    /// User-facing message for a first-page failure. Timeouts and
    /// network-down errors get distinct, actionable copy instead of a
    /// raw stacktrace-ish string.
    private static func describeLibraryChangeError(_ error: Error) -> String {
        if error is LibraryChangeTimeoutError {
            return "Server didn't respond in time. It may be offline or very slow."
        }
        if let api = error as? APIError {
            switch api {
            case .networkError(let message):
                return "Couldn't reach the server: \(message)"
            case .unauthorized:
                return "Your session has expired. Please sign in again."
            case .serverError(let code, let message):
                return "Server error (\(code)): \(message)"
            case .decodingError(let message):
                return "Server response wasn't valid: \(message)"
            case .noToken:
                return "Not signed in."
            default:
                return api.localizedDescription
            }
        }
        if (error as NSError).code == NSURLErrorCancelled {
            return "Load cancelled."
        }
        return "Couldn't load library: \(error.localizedDescription)"
    }

    // MARK: - Date group completion

    /// The list is in the order clips were added: its days are the days they
    /// were added on, not taken on.
    public var listsByAdded: Bool { filters.sortField == "created_at" }

    /// When a clip is listed at, as a grid's days and their names read it: when
    /// it was taken, or, in a list by when clips were added, when it was added.
    /// The one place that says which, so a grid's days are the list's order.
    public func listedAt(_ clip: AssetPageItem) -> String? {
        guard listsByAdded else { return clip.takenAt }
        guard let added = clip.createdAt else { return nil }
        if let known = addedAt[added] { return known }
        let own = addedInOwnClock(added)
        addedAt[added] = own
        return own
    }
    /// `addedInOwnClock` of each `created_at` asked about: a grid asks again
    /// for every clip each time more are listed, and reading a time is slow.
    private var addedAt: [String: String?] = [:]

    /// The day a clip is listed under (YYYY-MM-DD), "" when it has no date: as
    /// the grid has them.
    private func dateKey(for asset: AssetPageItem) -> String {
        listedAt(asset).flatMap(dayKey) ?? ""
    }

    // MARK: - Asset detail

    public func loadAssetDetail(assetId: String) async {
        guard let client else { return }

        // The open clip from here on. What is known of it is there at once
        // (`selectedAssetId`). Asking again, for a clip that is open already,
        // keeps what is shown until the fresh answer comes.
        selectedAssetId = assetId
        clipDetail.ask(assetId, known: learnedDetails[assetId])
        clipRating.ask(assetId, known: learnedRatings[assetId])

        do {
            let detail: AssetDetail = try await client.get("/v1/assets/\(assetId)")
            learnedDetails[assetId] = detail
            // Swiped on to another clip while these were on their way: kept
            // for a swipe back, and not the open clip's.
            guard clipDetail.answer(detail, for: assetId) else { return }
            // A demo session may only read, and a demo server answers
            // ratings lookups 404: ask only where stars can be set.
            if !appContext.readsOnly {
                // Asked with it: the clips a swipe leads to, so their
                // hearts are right as they come in.
                let ids = [assetId] + PhotoPages.ahead(of: assetId, in: lightboxPages)
                let asked = ratingsAsked
                learn(lookedUp: try await client.lookupRatings(assetIds: ids), of: ids, asked: asked)
            }
        } catch {
            guard selectedAssetId == assetId else { return }
            let said = "Couldn't open it. \(APIError.said(error))"
            if clipDetail.value == nil { clipDetail.fail(said, for: assetId) }
            clipRating.fail(said, for: assetId)
            self.error = said
            return
        }
        learnAhead(of: assetId, client: client)
    }

    /// The stars and hearts a lookup came back with, for `ids`. `asked` is
    /// `ratingsAsked` as it was when the lookup was sent: a clip tapped or
    /// saved since, or being saved now, keeps what is on screen.
    func learn(lookedUp ratings: [String: Rating], of ids: [String], asked: [String: Int]) {
        for id in ids where ratingChanges[id]?.all == asked[id] && (ratingChanges[id]?.saving ?? 0) == 0 {
            learn(ratings[id] ?? .empty, for: id)
        }
    }

    /// A clip's stars and heart, as the server has them: kept while the
    /// viewer is open, and shown if it is the open clip.
    private func learn(_ rating: Rating, for assetId: String) {
        guard selectedAssetId != nil else { return }
        savedRatings[assetId] = rating
        learnedRatings[assetId] = rating
        clipRating.answer(rating, for: assetId)
    }

    /// Ask ahead for the details of the clips a swipe leads to, as their
    /// pictures are (`PhotoPages.ahead`): the bars are then right the moment
    /// one comes in. Nothing waits on it.
    private func learnAhead(of assetId: String, client: APIClient) {
        aheadTask?.cancel()
        let ids = PhotoPages.ahead(of: assetId, in: lightboxPages).filter { learnedDetails[$0] == nil }
        aheadTask = ids.isEmpty ? nil : Task { [weak self] in
            for id in ids {
                guard let detail: AssetDetail = try? await client.get("/v1/assets/\(id)") else { continue }
                guard let self, !Task.isCancelled, self.selectedAssetId != nil else { return }
                self.learnedDetails[id] = detail
                // Swiped there while it was on its way.
                self.clipDetail.answer(detail, for: id)
            }
        }
    }

    /// Save a tap on a star or the heart. It is on screen already
    /// (`currentRating` was set). The server's answer is for the clip that
    /// was tapped, whichever is open by the time it comes. One that can't be
    /// saved goes back to what the server last said.
    public func updateCurrentRating(_ body: RatingUpdateBody) {
        guard let client, let assetId = selectedAssetId, knowsRating else { return }
        let tap = ratingChanges[assetId]?.taps
        ratingChanges[assetId, default: RatingChanges()].saving += 1

        Task {
            let saved = await saveRating(body, of: assetId)
            // The viewer closed meanwhile: nothing of it is kept.
            guard var changes = ratingChanges[assetId] else { return }
            changes.saving -= 1
            changes.all += 1
            ratingChanges[assetId] = changes
            // Tapped again meanwhile: that tap's save has the last word.
            let isLatest = changes.taps == tap
            if let saved {
                if isLatest { learn(saved, for: assetId) }
                return
            }
            guard isLatest else { return }
            // Back at once, by what is known here: with no connection the
            // server can't be asked, and the tap would go on looking saved.
            if let before = savedRatings[assetId] { learn(before, for: assetId) }
            let asked = ratingsAsked
            if let truth = try? await client.lookupRatings(assetIds: [assetId]) {
                learn(lookedUp: truth, of: [assetId], asked: asked)
            }
        }
    }

    /// Save a clip's stars, heart or color. Tries twice; if neither saves,
    /// says so (`notice`), whatever is on screen by then, and gives nil. The
    /// one way a single clip's are saved, so none fails without a word.
    @discardableResult
    func saveRating(_ body: RatingUpdateBody, of assetId: String) async -> Rating? {
        guard let client else { return nil }
        if let saved = try? await client.updateRating(assetId: assetId, body: body) { return saved }
        do {
            return try await client.updateRating(assetId: assetId, body: body)
        } catch {
            notice = Notice("Couldn't save the \(body.what): \(APIError.said(error))", isProblem: true)
            return nil
        }
    }

    /// Apply a filter from the lightbox metadata sidebar. Closes the
    /// lightbox and sets the filter, which triggers a reload via the
    /// `filters` didSet.
    public func applyFilterFromLightbox(_ filter: BrowseFilter) {
        closeLightbox()
        filters = filter
    }

    /// Apply a filter by merging specific fields into the current filter.
    /// Closes the lightbox. Preserves sort and library selection.
    /// Merge a new filter constraint into the current filters, close the
    /// lightbox, and reload. Stacks with existing filters rather than
    /// replacing them.
    public func applyMetadataFilter(_ build: (inout BrowseFilter) -> Void) {
        var merged = filters
        build(&merged)
        applyFilterFromLightbox(merged)
    }

    /// A detail tapped in the viewer (`ClipFact`). The viewer closes, and
    /// the list it was opened from is narrowed to the clips that share the
    /// detail, on top of the words and filters already on: nil.
    ///
    /// Opened from a list of its own that is no search (a person's page, a
    /// project), there is nothing here to narrow. Then: the filters for a
    /// search somewhere that can show one, for the caller to start
    /// (`show(filteredBy:)`). They begin from what would list that page,
    /// where something would (`overrideAsFilter`).
    public func narrowFromViewer(_ narrow: (inout BrowseFilter) -> Void) -> BrowseFilter? {
        guard displayedAssetIdsOverride != nil else {
            applyMetadataFilter(narrow)
            return nil
        }
        var filters = overrideAsFilter ?? BrowseFilter()
        narrow(&filters)
        closeLightbox()
        return filters
    }

    /// These filters and no words, in place of whatever was listed: a
    /// search begun from somewhere else.
    public func show(filteredBy filters: BrowseFilter) {
        isResetting = true // the reload below is the only one
        self.filters = filters
        isResetting = false
        clearSelection()
        personSuggestions = []
        clearSearch()
    }

    public func closeLightbox() {
        selectedAssetId = nil
        // Clear any People-view installed prev/next override so the next
        // lightbox open from the library grid uses the normal mode list.
        displayedAssetIdsOverride = nil
        overrideAsFilter = nil
        displayedFaceIdsOverride = nil
        // Clear any cluster-review face highlight so the next lightbox
        // open doesn't pop a stale popover.
        pendingHighlightFaceId = nil
        videoStart = nil
    }

    // MARK: - Search

    /// User-initiated search (from search bar). Filters are NOT cleared
    /// — they stack. The user clears filters explicitly via the chiclet
    /// bar's "Clear all" button.
    public func performSearch() async {
        // Commit the search text and clear the input field
        committedSearchQuery = searchQuery.trimmingCharacters(in: .whitespacesAndNewlines)
        searchQuery = "" // Clear field — chiclet represents the search
        await executeSearch()
    }

    /// Search for these words, with the filters that are on; without any,
    /// back to the list.
    public func search(for words: String) async {
        let words = words.trimmingCharacters(in: .whitespacesAndNewlines)
        if words.isEmpty {
            clearSearch()
        } else {
            searchQuery = ""
            committedSearchQuery = words
            await executeSearch()
        }
    }

    /// These words with another state's filters: a library's search carried
    /// on across every library.
    public func search(for words: String, filteredLike other: BrowseState) async {
        isResetting = true // one search, not one for the filters too
        filters = other.filters
        isResetting = false
        clearSelection()
        await search(for: words)
    }

    /// No words and no filters: everything again.
    public func clearSearchAndFilters() {
        isResetting = true
        filters.clearAll()
        selectedPath = nil
        isResetting = false
        clearSearch()
    }

    /// The words the results on screen are for; empty when it's no search.
    public var wordsSearched: String { mode == .search ? committedSearchQuery : "" }

    /// Internal search that preserves existing filters. Used when
    /// code (not the user) triggers a search — e.g., tag click from
    /// the lightbox, which is a refinement, not a new intent.
    public func executeSearch() async {
        let query = committedSearchQuery.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !query.isEmpty, let client else { return }

        searching += 1
        let mine = searching
        mode = .search
        isSearching = true
        searchResults = []
        searchTotal = 0
        error = nil

        do {
            // Use unified /v1/query with all filters + search query.
            // The filter algebra sends ALL structured filters alongside
            // the text search, eliminating the old search/browse gap.
            //
            // A search covers every library unless it was started where the
            // place says what it covers: a library's own page
            // (`.openLibrary`), or the libraries listed together. Anywhere
            // else, someone who types "Cards" wants their card photos, not
            // those in whichever library happens to be open. selectedPath
            // goes with the library: a folder only makes sense inside one.
            let inLibrary = scope == .openLibrary || scope == .librariesTogether
            let items = filters.queryItems(
                libraryId: inLibrary ? librariesListed : nil,
                pathPrefix: inLibrary ? selectedPath : nil,
                searchQuery: query,
                limit: 500
            )

            let response: QueryResponse = try await client.get(
                "/v1/query", queryItems: items
            )
            guard searching == mine else { return } // another was asked for since
            // Convert QueryItem to SearchHit for compatibility with existing views
            searchResults = response.items.map { item in
                SearchHit(
                    type: "image",
                    assetId: item.assetId,
                    libraryId: item.libraryId,
                    libraryName: item.libraryName,
                    relPath: item.relPath,
                    thumbnailKey: item.thumbnailKey,
                    proxyKey: item.proxyKey,
                    description: item.searchContext?.snippet ?? "",
                    tags: [],
                    score: item.searchContext?.score ?? 0,
                    source: item.searchContext?.hitType ?? "query",
                    cameraMake: item.cameraMake,
                    cameraModel: item.cameraModel,
                    sceneId: nil,
                    startMs: item.searchContext?.startMs,
                    endMs: item.searchContext?.endMs,
                    mediaType: item.mediaType,
                    fileSize: item.fileSize,
                    durationSec: item.durationSec,
                    width: item.width,
                    height: item.height,
                    takenAt: item.takenAt,
                    snippet: item.searchContext?.snippet,
                    language: nil
                )
            }
            listed(searchResults.map(\.assetId))
            searchTotal = response.totalEstimate ?? response.items.count
        } catch {
            guard searching == mine else { return }
            self.error = APIError.said(error)
        }

        isSearching = false
    }

    public func clearSearch() {
        searching += 1
        isSearching = false
        searchQuery = ""
        committedSearchQuery = ""
        searchResults = []
        searchTotal = 0
        mode = .library
        // Reload library assets with current filters (tag, camera, etc.)
        // so stale pre-search data doesn't show.
        reloadAssets()
    }

    // MARK: - Similarity

    func findSimilar(assetId: String) async {
        guard let client, let libraryId = selectedLibraryId else { return }

        mode = .similar(assetId)
        similarSourceId = assetId
        isFindingSimilar = true
        similarResults = []
        similarTotal = 0
        error = nil
        closeLightbox()

        do {
            // Pass the embedding model so the server looks up the right
            // vectors: the platform BrowseAppContext names the server's
            // CLIP model, the one the scheduler embeds every photo with.
            let embeddingModelId = appContext.embeddingModelId
            let embeddingModelVersion = appContext.embeddingModelVersion

            var params: [String: String] = [
                "asset_id": assetId,
                "library_id": libraryId,
                "limit": "50",
                "model_id": embeddingModelId,
                "model_version": embeddingModelVersion,
            ]

            // Map the filter UI's media-type picker onto `/v1/similar`'s
            // `asset_types` query (comma-separated, "image"/"video"). The
            // similar endpoint also accepts camera_make/camera_model/
            // from_ts/to_ts but on different param names than /v1/search;
            // we plumb only `asset_types` for now since that's the user-
            // visible filter the picker drives. The other dimensions can
            // be added incrementally as the UI exposes them in similar
            // mode.
            if let mediaType = filters.mediaType {
                params["asset_types"] = mediaType
            }

            let response: SimilarityResponse = try await client.get(
                "/v1/similar", query: params
            )
            similarResults = response.hits
            listed(similarResults.map(\.assetId))
            similarTotal = response.total
        } catch {
            self.error = "Couldn't look for similar photos. \(APIError.said(error))"
        }

        isFindingSimilar = false
    }

    // MARK: - Directory tree

    public func loadRootDirectories() async {
        guard let client, let libraryId = selectedLibraryId else { return }
        do {
            let nodes: [DirectoryNode] = try await client.get(
                "/v1/libraries/\(libraryId)/directories"
            )
            // Reject stale writebacks after a library change mid-flight —
            // otherwise the directory tree for the PREVIOUS library lands
            // in the new library's sidebar.
            guard selectedLibraryId == libraryId else { return }
            directories = nodes
        } catch {
            // Non-fatal — grid still works without tree. Cancellation and
            // library-change races are absorbed silently.
        }
    }

    func loadChildDirectories(parentPath: String) async {
        guard let client, let libraryId = selectedLibraryId else { return }
        do {
            let nodes: [DirectoryNode] = try await client.get(
                "/v1/libraries/\(libraryId)/directories",
                query: ["parent": parentPath]
            )
            guard selectedLibraryId == libraryId else { return }
            childDirectories[parentPath] = nodes
        } catch {
            // Non-fatal
        }
    }

    public func toggleExpanded(path: String) {
        if expandedPaths.contains(path) {
            expandedPaths.remove(path)
        } else {
            expandedPaths.insert(path)
            if childDirectories[path] == nil {
                Task { await loadChildDirectories(parentPath: path) }
            }
        }
    }

    public func selectPath(_ path: String?) {
        selectedPath = path
    }

    // MARK: - Person search

    /// Search for people matching the query (debounced by caller).
    func searchPeople(query: String) async {
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, let client else {
            personSuggestions = []
            return
        }

        do {
            let response: PersonListResponse = try await client.get(
                "/v1/people", query: ["q": trimmed, "limit": "10"]
            )
            personSuggestions = response.items
        } catch {
            personSuggestions = []
        }
    }

    /// Filter the grid to show only a specific person's assets.
    public func filterByPerson(_ person: PersonItem) {
        isResetting = true // the reload below is the only one
        filters.personId = person.personId
        filters.personDisplayName = person.displayName
        isResetting = false
        personSuggestions = []
        searching += 1 // it replaces the search, one under way too
        isSearching = false
        searchQuery = ""
        committedSearchQuery = ""
        mode = .library
        // Reload assets with the person filter applied. Can't use
        // resetAndLoad() — it wipes filters. reloadAssets() preserves
        // them and re-fetches from page 1.
        reloadAssets()
    }

    /// Clear the person filter.
    public func clearPersonFilter() {
        filters.personId = nil
        filters.personDisplayName = nil
    }

    /// Debounced person search triggered by search text changes.
    public func debouncedPersonSearch(query: String) {
        personSearchTask?.cancel()
        personSearchTask = Task {
            try? await Task.sleep(for: .milliseconds(400))
            guard !Task.isCancelled else { return }
            await searchPeople(query: query)
        }
    }

    // MARK: - Keyboard navigation

    public func navigateLightbox(direction: Int) {
        guard let currentId = selectedAssetId else { return }
        let ids = displayedAssetIds
        guard let currentIndex = ids.firstIndex(of: currentId) else { return }
        let newIndex = currentIndex + direction
        guard ids.indices.contains(newIndex) else { return }
        focus(at: newIndex)
        Task { await loadAssetDetail(assetId: ids[newIndex]) }
    }

    /// The lightbox's pages (`PhotoPages`): what a sideways swipe moves
    /// through on a phone.
    public var lightboxPages: [String] {
        PhotoPages.pages(displayedAssetIds, open: selectedAssetId)
    }

    /// A swipe has brought another page in: it is the open clip from
    /// this call on, and its details follow. Unlike `showInLightbox`,
    /// the open clip changes before this returns, so the pages and it
    /// never disagree about what is showing.
    public func turnLightbox(to assetId: String) {
        guard assetId != selectedAssetId else { return }
        if let index = displayedAssetIds.firstIndex(of: assetId) { focus(at: index) }
        selectedAssetId = assetId
        turnTask = Task { await loadAssetDetail(assetId: assetId) }
    }

    /// Show another clip in the lightbox: next and previous go on from it.
    public func showInLightbox(_ assetId: String) async {
        if let index = displayedAssetIds.firstIndex(of: assetId) { focus(at: index) }
        await loadAssetDetail(assetId: assetId)
    }

    private func focus(at newIndex: Int) {
        focusedIndex = newIndex
        // Chain the cluster-review face highlight: if the cluster
        // review installed a parallel face_id list, look up the face
        // id at the new index and arm `pendingHighlightFaceId` so the
        // lightbox auto-opens the assign popover on it. Without this,
        // navigation would walk asset-to-asset without surfacing the
        // cluster's actual face on each photo.
        if let faceIds = displayedFaceIds,
           faceIds.indices.contains(newIndex) {
            pendingHighlightFaceId = faceIds[newIndex]
        }
    }

    /// Has a next asset to navigate to. Used by the lightbox face
    /// auto-advance after tagging a highlighted face — when the user
    /// finishes the last cluster face we close instead of no-op'ing.
    var hasNextAsset: Bool {
        guard let currentId = selectedAssetId else { return false }
        let ids = displayedAssetIds
        guard let currentIndex = ids.firstIndex(of: currentId) else { return false }
        return currentIndex + 1 < ids.count
    }

    /// Advance focus by one (left -1 / right +1) through
    /// `displayedAssetIds`. ONLY meaningful while the lightbox is open
    /// — that's how lightbox prev/next works under the hood. The grid
    /// itself no longer has a visible focus concept; PgUp/PgDn etc.
    /// scroll the viewport directly via `scrollPageBy` instead.
    func moveFocus(direction: Int) {
        let ids = displayedAssetIds
        let newIndex = focusedIndex + direction
        if ids.indices.contains(newIndex) {
            focusedIndex = newIndex
            if selectedAssetId != nil {
                Task { await loadAssetDetail(assetId: ids[newIndex]) }
            }
        }
    }

    // (Scrolling is now handled directly by the grid view talking to
    // its underlying NSScrollView via the introspector — see
    // `pendingScrollCommand` / `sendScrollCommand` above. BrowseState
    // doesn't need to know anything about layout rows or visible
    // cells for scroll dispatch.)
}

/// Thrown when the first-page load for a library switch exceeds the
/// configured timeout. Surfaced in the overlay as a human-readable
/// "Server didn't respond in time" message.
struct LibraryChangeTimeoutError: Error, Sendable {}
