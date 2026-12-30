import SwiftUI

#if os(iOS)

/// The iPhone's grid, by day: one place for Photos, Projects, People and
/// Favorites (and search results, which stay in their own order), so a change
/// here shows in all of them.
///
/// Generic over the item type so each call site keeps its own data
/// shape (AssetPageItem, ProjectAsset, PersonClip, QueryItem).
/// Each item supplies its own date string, asset id, and is-video flag
/// via closures, plus a tap handler and a "near the end" hook for
/// pagination.
///
/// Items whose `shape` is known are shown whole, in rows that fill the width
/// (`MediaLayout`); others, and those with a caption, two to a row.
///
/// Holding a photo starts choosing, as Select photos does; then a tap chooses,
/// and a day's circle the whole day. Selection is shared via
/// `BrowseState.selectedAssetIds` so the existing `SelectionToolbarView`
/// works without modification across every grid that uses this view.
public struct DateGroupedGrid<Item: Identifiable>: View {
    @ObservedObject public var browseState: BrowseState
    public let items: [Item]
    public let client: APIClient?
    public let dateString: (Item) -> String?
    public let assetId: (Item) -> String
    public let isVideo: (Item) -> Bool
    /// A video's length, when it's known.
    public let seconds: (Item) -> Double?
    /// Width / height. Nil: this grid's items don't say.
    public let shape: ((Item) -> Double)?
    public let onTap: (Item) -> Void
    public let onLastItemAppear: (Item) -> Void
    public let isLoading: Bool
    public let listed: DaysListed
    /// Chooses a day, or lets go of it. Nil: what's listed of it is chosen.
    public let chooseDay: ((DateBucket<Item>) -> Void)?
    /// Where the days are of `browseState`'s own list, for a handle to jump
    /// through them: it has the list go on. Another list has a handle once all
    /// of it is here.
    public let rail: DaysRail?
    /// Where a day's photos are from, said beside its name.
    public let from: ((DateBucket<Item>) -> String)?
    /// Optional caption rendered below each cell. Used by search to
    /// surface the matched AI description so users can see *why* a
    /// result came back without tapping into every photo. Default nil
    /// keeps Photos / Projects / Favorites unaffected.
    /// Returns `AttributedString` so the search grid can highlight
    /// matched terms inside the caption.
    public let caption: ((Item) -> AttributedString?)?
    /// When true (default), items are grouped into date sections
    /// sorted most-recent-first. When false, items render in their
    /// insertion order with no section headers — used by search,
    /// where the input is already in BM25 relevance order and date
    /// grouping would silently re-sort it chronologically and undo
    /// the server-side ranking.
    public let groupByDate: Bool

    /// The demo can't do anything with what's chosen: there's no choosing.
    @Environment(\.readsOnly) private var readsOnly
    @Environment(\.gridHeader) private var header
    @Environment(\.gridFooter) private var footer
    @State private var width: CGFloat = 0
    @State private var made = Made()
    @State private var place = GridPlace()
    /// A finger has the handle: the photos rush by.
    @State private var isRushing = false

    public init(
        browseState: BrowseState,
        items: [Item],
        client: APIClient?,
        dateString: @escaping (Item) -> String?,
        assetId: @escaping (Item) -> String,
        isVideo: @escaping (Item) -> Bool = { _ in false },
        seconds: @escaping (Item) -> Double? = { _ in nil },
        shape: ((Item) -> Double)? = nil,
        isLoading: Bool = false,
        listed: DaysListed = .all,
        chooseDay: ((DateBucket<Item>) -> Void)? = nil,
        rail: DaysRail? = nil,
        from: ((DateBucket<Item>) -> String)? = nil,
        onTap: @escaping (Item) -> Void,
        onLastItemAppear: @escaping (Item) -> Void = { _ in },
        caption: ((Item) -> AttributedString?)? = nil,
        groupByDate: Bool = true
    ) {
        self.browseState = browseState
        self.items = items
        self.client = client
        self.dateString = dateString
        self.assetId = assetId
        self.isVideo = isVideo
        self.seconds = seconds
        self.shape = shape
        self.isLoading = isLoading
        self.listed = listed
        self.chooseDay = chooseDay
        self.rail = rail
        self.from = from
        self.onTap = onTap
        self.onLastItemAppear = onLastItemAppear
        self.caption = caption
        self.groupByDate = groupByDate
    }

    /// A day's name, or the photos side by side under it. One flat list, so
    /// only the rows near the screen are made.
    private struct Row: Identifiable {
        enum Kind {
            case day(DateBucket<Item>)
            case photos([(item: Item, size: CGSize)])
        }
        let id: GridRowID
        let kind: Kind
    }

    /// The rows as they were last laid out. A long list has thousands, and most
    /// of what draws the grid again (a photo chosen, a spinner) changes none.
    private final class Made {
        var all: [Item] = []
        var trashed: Set<String> = []
        var width: CGFloat = 0
        var items: [Item] = []
        var rows: [Row] = []
        /// Each day's rows, the latest first.
        var days: [(day: String, rows: Range<Int>)] = []
        /// Where those days are, from what's listed.
        var rail: DaysRail?
        /// The items whose clip is in the list earlier too. A search finds a
        /// video once for each scene that matches; the photo viewer opens
        /// from, and closes into, the first of its cells (`opensPhoto`).
        var again: Set<Item.ID> = []

        /// Where a point of the list is: a day that isn't in it, where the one
        /// before it is.
        func row(at point: DaysRail.Point) -> GridRowID? {
            guard let day = days.first(where: { $0.day <= point.day }) ?? days.last else { return nil }
            let part = day.day == point.day ? point.part : 0
            return rows[min(day.rows.lowerBound + Int(part * Double(day.rows.count)), day.rows.upperBound - 1)].id
        }
    }

    /// The items to show, laid out in rows.
    private func laidOut() -> Made {
        // The same array, not one that's equal: comparing them would take as long.
        // It's kept, so another can't be where it was.
        let isSame = all(self.items, isThe: made.all)
        if isSame, made.width == width, made.trashed == browseState.trashedIds { return made }
        made.all = self.items
        made.trashed = browseState.trashedIds
        made.width = width
        // Before counting dates or finding the last one, which loads more.
        made.items = browseState.inSight(self.items, id: assetId)
        var seen = Set<String>(), again = Set<Item.ID>()
        for item in made.items where !seen.insert(assetId(item)).inserted { again.insert(item.id) }
        made.again = again
        made.rows = []
        made.days = []
        made.rail = nil
        guard width > 0 else { return made } // not measured yet
        guard groupByDate else {
            made.rows = photoRows(made.items, day: "")
            return made
        }
        let days = bucketByDate(made.items, dateString: dateString, assetId: assetId)
        for day in days {
            let first = made.rows.count
            made.rows.append(Row(id: GridRowID(day: day.dateISO ?? "", item: nil), kind: .day(day)))
            made.rows += photoRows(day.items, day: day.dateISO ?? "")
            made.days.append((day.dateISO ?? "", first..<made.rows.count))
        }
        made.rail = DaysRail(days.compactMap { day in
            day.dateISO.map { DaysRail.Day(day: $0, count: day.items.count) }
        })
        return made
    }

    private func all(_ items: [Item], isThe other: [Item]) -> Bool {
        items.count == other.count && items.withUnsafeBufferPointer { a in
            other.withUnsafeBufferPointer { b in a.baseAddress == b.baseAddress }
        }
    }

    private func photoRows(_ items: [Item], day: String) -> [Row] {
        func id(_ at: Int) -> GridRowID {
            GridRowID(day: day, item: items[at].id, part: Double(at) / Double(items.count))
        }
        let spacing = MediaGridLayoutConstants.spacing
        let room = width - 2 * spacing
        if let shape, caption == nil {
            let layout = MediaLayout.compute(
                aspectRatios: items.map(shape),
                containerWidth: room,
                targetRowHeight: MediaGridLayoutConstants.rowHeight(inWidth: width),
                spacing: spacing,
                nearestHeight: true
            )
            return layout.rows.map { row in
                Row(id: id(row[0]), kind: .photos(row.map { (items[$0], layout.frames[$0]) }))
            }
        }
        let side = (room - spacing) / 2
        return stride(from: 0, to: items.count, by: 2).map { at in
            let pair = items[at..<min(at + 2, items.count)]
            return Row(id: id(at), kind: .photos(pair.map { ($0, CGSize(width: side, height: side)) }))
        }
    }

    public var body: some View {
        let made = laidOut()
        let rail = self.rail ?? (listed.isAll ? made.rail : nil)
        ScrollViewReader { reader in
            photos(made, hasHandle: rail != nil)
                .overlay {
                    if let rail, !made.rows.isEmpty {
                        JumpHandle(rail: rail, place: place) { point in
                            place.wanted = .some(point)
                            goWhereWanted(reader)
                        } hold: { isHeld in
                            isRushing = isHeld
                            if isHeld { listOn() }
                        }
                    }
                }
                .onChange(of: made.items.count) { goWhereWanted(reader) }
                // The last page may have nothing in it.
                .onChange(of: browseState.hasMoreAssets) { goWhereWanted(reader) }
        }
        .environment(\.isRushing, isRushing)
        .onChange(of: browseState.listing) { place.wanted = nil }
        .onDisappear {
            place.wanted = nil
            isRushing = false
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background {
            GeometryReader { geo in
                Color.clear
                    .onAppear { width = geo.size.width }
                    .onChange(of: geo.size.width) { width = geo.size.width }
            }
        }
        // Once for starting to choose, and once for each change of what's
        // chosen (a whole day at a time counts once). Not for stopping.
        .sensoryFeedback(.selection, trigger: [browseState.isSelecting ? 1 : 0, browseState.selectedAssetIds.count]) { _, now in
            now[0] == 1 || now[1] > 0
        }
        .overlay {
            // Every one it had was just moved to the trash.
            if made.items.isEmpty && !self.items.isEmpty && !isLoading {
                ContentUnavailableView("Nothing left here", systemImage: "photo.on.rectangle")
            }
        }
    }

    // MARK: - Jumping to a day

    /// Scroll to where the handle was put, once that's listed.
    private func goWhereWanted(_ reader: ScrollViewProxy) {
        guard let wanted = place.wanted else { return }
        if rail != nil, let point = wanted, !browseState.hasListed(point.day) { return listOn() }
        place.wanted = nil
        // Without a point, all the way up.
        guard let row = wanted.map({ made.row(at: $0) }) ?? (header == nil ? made.rows.first?.id : .header) else { return }
        reader.scrollTo(row, anchor: .top)
        place.jumped(to: row)
    }

    /// List on, for as long as the handle is held or put where nothing is listed yet.
    private func listOn() {
        guard rail != nil, !place.isListingOn else { return }
        place.isListingOn = true
        Task {
            await browseState.listOn { isRushing || place.wanted != nil }
            place.isListingOn = false
            // With all of it here, the grid goes there as it draws it.
            guard place.wanted != nil, browseState.hasMoreAssets else { return }
            place.wanted = nil
            browseState.notice = Notice("Couldn't load that far back. Try again.", isProblem: true)
        }
    }

    // MARK: - The rows

    private func photos(_ made: Made, hasHandle: Bool) -> some View {
        let items = made.items
        let lastId = items.last.map(assetId)
        return ScrollView {
            LazyVStack(alignment: .leading, spacing: MediaGridLayoutConstants.spacing) {
                if !items.isEmpty, let header { header.id(GridRowID.header) }
                ForEach(made.rows) { row in
                    switch row.kind {
                    case .day(let day):
                        DateBucketHeader(
                            label: day.label,
                            from: from?(day),
                            assetIds: day.assetIds,
                            isWhole: listed.isWhole(day.dateISO),
                            isChosen: browseState.hasChosen(
                                day.assetIds, day: day.dateISO, isWhole: listed.isWhole(day.dateISO)),
                            isSelecting: browseState.isSelecting,
                            choose: {
                                if let chooseDay { chooseDay(day) } else {
                                    browseState.selectGroup(day.assetIds, dateISO: nil)
                                }
                            }
                        )
                    case .photos(let photos):
                        HStack(alignment: .top, spacing: MediaGridLayoutConstants.spacing) {
                            ForEach(photos, id: \.item.id) { photo in
                                cell(photo.item, size: photo.size, lastId: lastId)
                            }
                        }
                    }
                }

                if isLoading {
                    ProgressView()
                        .padding()
                        .frame(maxWidth: .infinity)
                } else if !items.isEmpty, listed.isAll, let footer {
                    footer
                        .frame(maxWidth: .infinity)
                }
            }
            .scrollTargetLayout()
            .padding(MediaGridLayoutConstants.spacing)
        }
        .scrollPosition(id: Binding(get: { place.top }, set: { place.scrolled(to: $0) }), anchor: .top)
        // The handle says where this is in all of the list, not in what's come of it.
        .scrollIndicators(hasHandle ? .hidden : .automatic)
    }

    @ViewBuilder
    private func cell(_ item: Item, size: CGSize, lastId: String?) -> some View {
        let id = assetId(item)
        let selected = browseState.selectedAssetIds.contains(id)
        let selecting = browseState.isSelecting
        VStack(alignment: .leading, spacing: 4) {
            AssetGridCell(
                assetId: id,
                isVideo: isVideo(item),
                seconds: seconds(item),
                shape: size.width / max(size.height, 1),
                isSelected: selected,
                showsCircle: selecting,
                client: client,
                onToggleSelect: {
                    browseState.toggleSelection(assetId: id)
                }
            )
            .frame(height: size.height)
            .opensPhoto(made.again.contains(item.id) ? nil : id, in: browseState.scope)
            if let captionText = caption?(item),
               !String(captionText.characters).isEmpty {
                Text(captionText)
                    .font(.caption2)
                    .foregroundColor(.secondary)
                    .lineLimit(2)
                    .truncationMode(.tail)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 2)
            }
        }
        .frame(width: size.width)
        .contentShape(Rectangle())
        .onTapGesture {
            if selecting {
                browseState.toggleSelection(assetId: id)
            } else {
                onTap(item)
            }
        }
        .onLongPressGesture(minimumDuration: 0.4) {
            if !readsOnly { browseState.toggleSelection(assetId: id) }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(spoken(item))
        .accessibilityAddTraits(selected ? [.isButton, .isSelected] : .isButton)
        .accessibilityAction { selecting ? browseState.toggleSelection(assetId: id) : onTap(item) }
        .accessibilityActions {
            if !readsOnly {
                Button(selected ? "Deselect" : "Select") { browseState.toggleSelection(assetId: id) }
            }
        }
        .onAppear {
            if id == lastId {
                onLastItemAppear(item)
            }
        }
        // It became the last one while on screen: those after it were trashed.
        .onChange(of: lastId) {
            if id == lastId {
                onLastItemAppear(item)
            }
        }
    }

    private func spoken(_ item: Item) -> String {
        var said = isVideo(item) ? "Video" : "Photo"
        if isVideo(item), let seconds = seconds(item) { said += ", \(clipLength(seconds))" }
        if let taken = dateString(item).flatMap({ takenAtText($0, date: .long, time: .short) }) { said += ", \(taken)" }
        if let caption = caption?(item) { said += ", " + String(caption.characters) }
        return said
    }
}

/// A day's name above its photos, with where they're from, or how many it has
/// once they've all been listed. While choosing, it has a circle for the whole day (holding the
/// name chooses it too).
struct DateBucketHeader: View {
    let label: String
    var from: String?
    let assetIds: [String]
    /// All of the day has been listed.
    let isWhole: Bool
    /// All of the day is chosen.
    let isChosen: Bool
    let isSelecting: Bool
    let choose: () -> Void
    @Environment(\.readsOnly) private var readsOnly

    var body: some View {
        HStack {
            if isSelecting {
                Image(systemName: isChosen ? "checkmark.circle.fill" : "circle")
                    .font(.title3)
                    .foregroundColor(isChosen ? Theme.accent : .secondary)
            }

            if let from {
                // Beside the day's name, or under it when they don't both fit.
                ViewThatFits(in: .horizontal) {
                    HStack { name; said(from) }
                    VStack(alignment: .leading, spacing: 0) { name; said(from) }
                }
            } else {
                name
            }
            if from == nil, isWhole {
                Text("\(assetIds.count)")
                    .font(.caption)
                    .foregroundColor(.secondary)
            }

            Spacer()
        }
        .padding(.horizontal, 8)
        .frame(minHeight: MediaGridLayoutConstants.headerHeight)
        .frame(maxWidth: .infinity)
        .contentShape(Rectangle())
        .onTapGesture {
            if isSelecting { choose() }
        }
        .onLongPressGesture(minimumDuration: 0.4) {
            if !readsOnly { choose() }
        }
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(isChosen ? [.isHeader, .isSelected] : .isHeader)
        .accessibilityActions {
            if !readsOnly {
                Button(isChosen ? "Deselect the day" : "Select the day") { choose() }
            }
        }
    }

    private var name: some View {
        Text(label)
            .font(.headline)
            .foregroundColor(.primary)
    }

    private func said(_ from: String) -> some View {
        Text(from)
            .font(.subheadline)
            .foregroundColor(.secondary)
    }
}

#endif

private struct GridHeaderKey: EnvironmentKey {
    static var defaultValue: AnyView? { nil }
}

private struct GridFooterKey: EnvironmentKey {
    static var defaultValue: AnyView? { nil }
}

public extension EnvironmentValues {
    /// Shown above a grid's first photo, and scrolls away with it.
    var gridHeader: AnyView? {
        get { self[GridHeaderKey.self] }
        set { self[GridHeaderKey.self] = newValue }
    }

    /// Shown after a grid's last photo, once they've all been listed.
    var gridFooter: AnyView? {
        get { self[GridFooterKey.self] }
        set { self[GridFooterKey.self] = newValue }
    }
}
