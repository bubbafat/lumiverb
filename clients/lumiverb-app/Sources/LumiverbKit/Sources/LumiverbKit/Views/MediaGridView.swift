import SwiftUI

/// Layout constants for the justified-row media grid. Public so the
/// macOS-side `NSScrollViewIntrospector` callback can match the grid's
/// row height when configuring `NSScrollView.verticalLineScroll` (so one
/// arrow-key press scrolls roughly one row, not the AppKit default
/// ~10pt). iOS doesn't need this — touch scrolling has no concept of
/// "one line" — but it's harmless to expose.
public enum MediaGridLayoutConstants {
    #if os(iOS)
    // For the similar photos' rows; the other grids' is `rowHeight(inWidth:)`.
    public static let targetRowHeight: CGFloat = 180
    public static let spacing: CGFloat = 2
    #else
    public static let targetRowHeight: CGFloat = 180
    public static let spacing: CGFloat = 4
    #endif
    /// How high the iPhone's rows aim to be in a grid this wide: two photos
    /// or videos lying down side by side, or three or four standing up, on
    /// any phone.
    public static func rowHeight(inWidth width: CGFloat) -> CGFloat {
        min(width * 0.39, 200)
    }
    /// `verticalLineScroll` target for AppKit's `NSScrollView`. One arrow
    /// key tap should advance roughly one row.
    public static var verticalLineScrollHeight: CGFloat {
        targetRowHeight + spacing
    }
    /// Height of date section headers.
    public static let headerHeight: CGFloat = 40
}

/// Justified-row grid of asset thumbnails with date-section headers,
/// multi-select, and infinite scroll.
///
/// Assets are grouped by date (when they were taken) and
/// rendered in sections with date headers. Each header shows the date
/// label, asset count, and a select-all checkbox. Cells support both
/// browse mode (tap → lightbox) and select mode (tap → toggle selection,
/// Cmd+click on macOS enters select mode).
public struct MediaGridView<ScrollIntrospector: View>: View {
    @ObservedObject public var browseState: BrowseState
    public let client: APIClient?
    public let scrollIntrospector: ScrollIntrospector

    @Environment(\.scrollAccessor) private var scrollAccessor
    @Environment(\.collectionsState) private var collectionsState
    @State private var addToCollectionAssetId: String?

    public init(
        browseState: BrowseState,
        client: APIClient?,
        @ViewBuilder scrollIntrospector: () -> ScrollIntrospector
    ) {
        self.browseState = browseState
        self.client = client
        self.scrollIntrospector = scrollIntrospector()
    }

    /// A single row in the flattened grid: either a date header or an image row.
    /// Using a flat array of identifiable items avoids nested ForEach and
    /// @ViewBuilder closures, which LazyVStack recycles incorrectly.
    private enum GridRow: Identifiable {
        case header(DateGroup)
        case imageRow(sectionKey: String, rowIndex: Int, indices: [Int], layout: MediaLayout, assets: [AssetPageItem])

        var id: String {
            switch self {
            case .header(let group): return "h-\(group.label)"
            case .imageRow(let key, let idx, _, _, _): return "r-\(key)-\(idx)"
            }
        }
    }

    /// Build a flat list of GridRow items from date groups.
    private static func buildGridRows(dateGroups: [DateGroup], containerWidth: CGFloat) -> [GridRow] {
        var rows: [GridRow] = []
        for group in dateGroups {
            rows.append(.header(group))
            let layout = MediaLayout.compute(
                aspectRatios: group.assets.map { $0.aspectRatio },
                containerWidth: containerWidth,
                targetRowHeight: MediaGridLayoutConstants.targetRowHeight,
                spacing: MediaGridLayoutConstants.spacing
            )
            let sectionKey = group.dateISO ?? group.label
            for (idx, row) in layout.rows.enumerated() {
                rows.append(.imageRow(
                    sectionKey: sectionKey,
                    rowIndex: idx,
                    indices: row,
                    layout: layout,
                    assets: group.assets
                ))
            }
        }
        return rows
    }

    public var body: some View {
        #if os(iOS)
        iosBody
        #else
        macBody
        #endif
    }

    #if os(iOS)
    /// iOS body: shared `DateGroupedGrid`. Photos / Collections / People
    /// / Favorites all use the same component so changes propagate.
    @ViewBuilder
    private var iosBody: some View {
        DateGroupedGrid(
            browseState: browseState,
            items: browseState.assets,
            client: client,
            dateString: { $0.takenAt },
            assetId: { $0.assetId },
            isVideo: { $0.isVideo },
            seconds: { $0.durationSec },
            shape: { $0.aspectRatio },
            isLoading: browseState.isLoadingAssets,
            listed: browseState.dayStillLoading.map { .upTo($0) } ?? .all,
            chooseDay: { browseState.selectGroup($0.assetIds, dateISO: $0.dateISO ?? "") },
            rail: browseState.rail,
            from: browseState.scope == .librariesTogether
                ? { day in
                    Set(day.items.compactMap(\.libraryName))
                        .sorted { $0.localizedStandardCompare($1) == .orderedAscending }.joined(separator: ", ")
                } : nil,
            onTap: { asset in
                if let idx = browseState.assets.firstIndex(where: { $0.assetId == asset.assetId }) {
                    browseState.focusedIndex = idx
                }
                Task { await browseState.loadAssetDetail(assetId: asset.assetId) }
            },
            onLastItemAppear: { _ in
                Task { await browseState.loadNextPage() }
            }
        )
        .task(id: browseState.listing) { await browseState.loadRail() }
        .sheet(isPresented: Binding(
            get: { addToCollectionAssetId != nil },
            set: { if !$0 { addToCollectionAssetId = nil } }
        )) {
            if let assetId = addToCollectionAssetId, let cs = collectionsState {
                AddToCollectionSheet(collectionsState: cs, assetIds: [assetId])
            }
        }
    }
    #endif

    /// macOS body: original justified-row layout. Window width is
    /// generous enough that the variable-density look reads well.
    @ViewBuilder
    private var macBody: some View {
        GeometryReader { geo in
            let containerWidth = geo.size.width - MediaGridLayoutConstants.spacing * 2
            let dateGroups = groupAssetsByDate(browseState.assets)
            let gridRows = Self.buildGridRows(dateGroups: dateGroups, containerWidth: containerWidth)

            ScrollView {
                LazyVStack(alignment: .leading, spacing: MediaGridLayoutConstants.spacing) {
                    ForEach(gridRows) { item in
                        switch item {
                        case .header(let group):
                            DateHeaderView(group: group, browseState: browseState)
                        case .imageRow(_, _, let indices, let layout, let assets):
                            sectionRow(row: indices, layout: layout, assets: assets)
                        }
                    }

                    // Infinite scroll sentinel
                    Color.clear
                        .frame(height: 1)
                        .onAppear {
                            Task { await browseState.loadNextPage() }
                        }

                    if browseState.isLoadingAssets {
                        ProgressView()
                            .padding()
                            .frame(maxWidth: .infinity)
                    }
                }
                .padding(MediaGridLayoutConstants.spacing)
                .background(scrollIntrospector)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .onChange(of: browseState.pendingScrollCommand) { _, token in
                guard let token, let accessor = scrollAccessor else { return }
                accessor.apply(token.command)
            }
            .sheet(isPresented: Binding(
                get: { addToCollectionAssetId != nil },
                set: { if !$0 { addToCollectionAssetId = nil } }
            )) {
                if let assetId = addToCollectionAssetId, let cs = collectionsState {
                    AddToCollectionSheet(collectionsState: cs, assetIds: [assetId])
                }
            }
        }
    }
}

/// Standalone struct view for date headers. Receives the `DateGroup` and
/// `BrowseState` directly so SwiftUI re-evaluates the body (including
/// the tap closure) when the view is recycled by `LazyVStack`. Closures
/// captured in `@ViewBuilder` functions are NOT re-evaluated on recycle,
/// which caused the second header to fire the first header's action.
struct DateHeaderView: View {
    let group: DateGroup
    @ObservedObject var browseState: BrowseState

    var body: some View {
        let groupIds = group.assets.map(\.assetId)
        // The day the list ends in may have more to come: no count yet.
        let isWhole = (group.dateISO ?? "") != browseState.dayStillLoading
        let allSelected = browseState.hasChosen(groupIds, day: group.dateISO, isWhole: isWhole)

        HStack {
            Image(systemName: allSelected ? "checkmark.circle.fill" : "circle")
                .foregroundColor(allSelected ? .accentColor : .secondary)

            Text(group.label)
                .font(.headline)
                .foregroundColor(.primary)

            if isWhole {
                Text("\(group.assets.count)")
                    .font(.caption)
                    .foregroundColor(.secondary)
                    .padding(.horizontal, 6)
                    .padding(.vertical, 2)
                    .background(.quaternary)
                    .cornerRadius(8)
            }

            Spacer()
        }
        .frame(height: MediaGridLayoutConstants.headerHeight)
        .frame(maxWidth: .infinity)
        .background(Color.gray.opacity(0.15))
        .contentShape(Rectangle())
        .zIndex(1)
        .onTapGesture {
            browseState.selectGroup(groupIds, dateISO: group.dateISO ?? "")
        }
        .padding(.top, 8)
    }
}

extension MediaGridView {
    // MARK: - Row

    @ViewBuilder
    private func sectionRow(row: [Int], layout: MediaLayout, assets: [AssetPageItem]) -> some View {
        let rowHeight = row.first.map { layout.frames[$0].height } ?? MediaGridLayoutConstants.targetRowHeight
        HStack(spacing: MediaGridLayoutConstants.spacing) {
            ForEach(row, id: \.self) { index in
                let asset = assets[index]
                let size = layout.frames[index]
                let isSelected = browseState.selectedAssetIds.contains(asset.assetId)

                assetCellWithOverlays(
                    asset: asset,
                    isSelected: isSelected,
                    size: size
                )
                .onTapGesture {
                    handleTap(asset: asset)
                }
                .contextMenu {
                    AssetRatingContextMenu(
                        assetId: asset.assetId,
                        client: client
                    )
                    if collectionsState != nil && browseState.canAddToProjects {
                        Divider()
                        Button {
                            addToCollectionAssetId = asset.assetId
                        } label: {
                            Label("Add to a project…", systemImage: "folder.badge.plus")
                        }
                    }
                }
            }
        }
        .frame(height: rowHeight)
    }

    // MARK: - Cell

    /// Frame the image FIRST, then apply the selection circle and
    /// border as overlays so they're positioned relative to the
    /// cell's actual frame instead of the image's natural size.
    /// Without this, .aspectRatio(.fill) on the image overflows the
    /// cell, the selection indicators get pushed out of bounds, and
    /// the parent .clipped() crops them away — which is why
    /// portrait/odd-aspect photos rendered without a visible
    /// selection state when the user tapped "select date".
    @ViewBuilder
    private func assetCellWithOverlays(
        asset: AssetPageItem,
        isSelected: Bool,
        size: CGSize
    ) -> some View {
        AssetCellView(asset: asset, client: client)
            .frame(width: size.width, height: size.height)
            .clipped()
            .cornerRadius(2)
            .overlay(alignment: .topLeading) {
                // Selection circle — always visible so users know they
                // can select. Tapping the circle always toggles
                // selection (and enters selection mode), regardless of
                // the parent tap which opens the lightbox.
                Button {
                    browseState.toggleSelection(assetId: asset.assetId)
                } label: {
                    Image(systemName: isSelected ? "checkmark.circle.fill" : "circle")
                        .font(.title3)
                        .foregroundColor(isSelected ? .accentColor : .white.opacity(0.85))
                        .shadow(color: .black.opacity(0.5), radius: 2)
                        .padding(10)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }
            .overlay {
                if isSelected {
                    RoundedRectangle(cornerRadius: 2)
                        .strokeBorder(Color.accentColor, lineWidth: 3)
                }
            }
            .contentShape(Rectangle())
    }

    // MARK: - Tap handling

    private func handleTap(asset: AssetPageItem) {
        if browseState.isSelecting {
            browseState.toggleSelection(assetId: asset.assetId)
        } else {
            // Browse mode: open lightbox
            if let idx = browseState.assets.firstIndex(where: { $0.assetId == asset.assetId }) {
                browseState.focusedIndex = idx
            }
            Task { await browseState.loadAssetDetail(assetId: asset.assetId) }
        }
    }
}

/// Convenience initializer for callers (e.g. previews and test contexts)
/// that don't have a real platform scroll introspector to attach. The
/// grid will render correctly but scroll commands will silently no-op.
public extension MediaGridView where ScrollIntrospector == EmptyView {
    init(browseState: BrowseState, client: APIClient?) {
        self.init(browseState: browseState, client: client) { EmptyView() }
    }
}

/// A single cell in the media grid. Sized externally by `MediaGridView`
/// — the cell itself fills the frame given to it.
public struct AssetCellView: View {
    public let asset: AssetPageItem
    public let client: APIClient?

    public init(asset: AssetPageItem, client: APIClient?) {
        self.asset = asset
        self.client = client
    }

    public var body: some View {
        ZStack(alignment: .bottomLeading) {
            AuthenticatedImageView(
                assetId: asset.assetId,
                client: client,
                type: .thumbnail
            )
            .background(Color.gray.opacity(0.1))
            .clipped()

            // Video overlay: play icon + duration
            if asset.isVideo {
                Image(systemName: "play.fill")
                    .font(.title2)
                    .foregroundColor(.white.opacity(0.9))
                    .shadow(color: .black.opacity(0.5), radius: 4)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)

                if let duration = asset.durationSec {
                    Text(clipLength(duration))
                        .font(.caption2)
                        .fontWeight(.medium)
                        .padding(.horizontal, 4)
                        .padding(.vertical, 1)
                        .background(.ultraThinMaterial)
                        .cornerRadius(3)
                        .padding(4)
                }
            }
        }
        .cornerRadius(2)
        .contentShape(Rectangle())
    }
}

/// A video's length as its cell says it: 0:34, 12:05, 1:02:03.
func clipLength(_ seconds: Double) -> String {
    let total = seconds.isFinite ? max(0, Int(seconds)) : 0
    let m = total / 60
    let s = total % 60
    if m >= 60 {
        return String(format: "%d:%02d:%02d", m / 60, m % 60, s)
    }
    return String(format: "%d:%02d", m, s)
}
