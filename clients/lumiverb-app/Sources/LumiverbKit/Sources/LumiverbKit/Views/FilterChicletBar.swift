import SwiftUI

/// What a list is narrowed by, as chiclets: each says a filter and has an
/// X that lets go of it.
///
/// Above the photos they take one line, which scrolls sideways when it is
/// longer than the screen, with a "..." menu ("Clear All Filters", "Save
/// search as a project"). On an iPhone the menu stays at the end of the
/// line, in reach however long it is.
/// Where the search is changed (`wraps`), they take as many lines as they
/// need: every one in sight at once, with "Clear all filters" after them.
public struct FilterChicletBar: View {
    @ObservedObject public var browseState: BrowseState
    /// Filters the page shows already, by `ActiveFilter.id`: not said twice.
    private let besides: Set<String>
    /// On as many lines as they take, and no bar behind them: inside a
    /// panel, where the search is changed.
    private let wraps: Bool
    /// The words searched for, as a chiclet. Not where a field holds them.
    private let saysWords: Bool
    public var onSaveSmartCollection: (() -> Void)?

    public init(
        browseState: BrowseState, besides: Set<String> = [], wraps: Bool = false, saysWords: Bool = true,
        onSaveSmartCollection: (() -> Void)? = nil
    ) {
        self.browseState = browseState
        self.besides = besides
        self.wraps = wraps
        self.saysWords = saysWords
        self.onSaveSmartCollection = onSaveSmartCollection
    }

    /// How far the chiclets take to fade out before the menu.
    private static let fade: CGFloat = 20

    private var filterChiclets: [BrowseFilter.ActiveFilter] {
        browseState.filters.activeFilters.filter { !besides.contains($0.id) }
    }

    private var hasSearch: Bool {
        saysWords && browseState.mode == .search && !browseState.committedSearchQuery.isEmpty
    }

    public var body: some View {
        let totalCount = filterChiclets.count + (browseState.selectedPath != nil ? 1 : 0) + (hasSearch ? 1 : 0)

        if totalCount > 0 {
            if wraps {
                FlowLayout(spacing: 8) {
                    chiclets
                    Button("Clear all filters", action: clearAll)
                        .font(.caption)
                        .frame(minHeight: FilterChiclet.tap)
                        .padding(.horizontal, 4)
                        .contentShape(Rectangle())
                        .padding(.vertical, FilterChiclet.overhang)
                }
                .padding(.horizontal)
            } else {
                #if os(iOS)
                // The line is often longer than a phone is wide. It scrolls
                // under the menu, which stays at its end: "Clear All
                // Filters" is in reach however many there are, and the
                // chiclets fade out before it, which says there are more.
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 6) { chiclets }
                        .padding(.leading, MediaGridLayoutConstants.spacing + 4)
                        .padding(.trailing, FilterChiclet.tap + Self.fade)
                        .padding(.vertical, 6)
                }
                .mask {
                    HStack(spacing: 0) {
                        Rectangle()
                        LinearGradient(colors: [.black, .clear], startPoint: .leading, endPoint: .trailing)
                            .frame(width: Self.fade)
                        Color.clear.frame(width: FilterChiclet.tap)
                    }
                }
                .overlay(alignment: .trailing) { more }
                .background(.bar)
                #else
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 6) {
                        chiclets
                        more
                    }
                    .padding(.horizontal, MediaGridLayoutConstants.spacing + 4)
                    .padding(.vertical, 6)
                }
                .background(.bar)
                #endif
            }
        }
    }

    @ViewBuilder
    private var chiclets: some View {
        // Search query chiclet
        if hasSearch {
            FilterChiclet(label: "Search: \(browseState.committedSearchQuery)") {
                browseState.clearSearch()
            }
        }

        // Path filter (lives on BrowseState, not BrowseFilter)
        if let path = browseState.selectedPath {
            FilterChiclet(label: path, icon: "folder") {
                browseState.selectedPath = nil
            }
        }

        // BrowseFilter chiclets
        ForEach(filterChiclets) { chiclet in
            FilterChiclet(label: chiclet.label) {
                var f = browseState.filters
                chiclet.clear(&f)
                browseState.filters = f
            }
        }
    }

    private var more: some View {
        Menu {
            if onSaveSmartCollection != nil {
                Button {
                    onSaveSmartCollection?()
                } label: {
                    Label("Save search as a project", systemImage: "wand.and.stars")
                }
                Divider()
            }

            Button(role: .destructive, action: clearAll) {
                Label("Clear All Filters", systemImage: "xmark.circle")
            }
        } label: {
            Image(systemName: "ellipsis.circle")
                .font(.body)
                .foregroundColor(.secondary)
                .frame(minWidth: FilterChiclet.tap, minHeight: FilterChiclet.tap)
                .contentShape(Rectangle())
                // Taller than the bar's row: it reaches into the bar's own padding.
                .padding(.vertical, FilterChiclet.overhang)
        }
        .accessibilityLabel("More")
    }

    /// Every filter, and the folder. The words stay: they have a chiclet,
    /// or a field, of their own.
    private func clearAll() {
        browseState.filters.clearAll()
        browseState.selectedPath = nil
    }
}

/// A single filter chiclet: rounded pill with label + dismiss button.
struct FilterChiclet: View {
    let label: String
    /// An SF Symbol before the label: what kind of filter it is.
    var icon: String?
    let onClear: () -> Void

    #if os(iOS)
    // A finger is wider than a pointer.
    private static let height: CGFloat = 34
    private static let crossSize: CGFloat = 11
    /// What a finger gets, around the cross and the bar's menu.
    static let tap: CGFloat = Theme.minTap
    #else
    private static let height: CGFloat = 20
    private static let crossSize: CGFloat = 8
    static let tap: CGFloat = 20
    #endif
    /// How far a control of `tap` points stands out of the row, each side.
    static var overhang: CGFloat { -(tap - height) / 2 }

    var body: some View {
        HStack(spacing: 4) {
            if let icon {
                Image(systemName: icon)
                    .font(.caption)
                    .foregroundColor(.secondary)
                    .accessibilityHidden(true)
            }
            Text(label)
                .font(.caption)
                .lineLimit(1)

            Button {
                onClear()
            } label: {
                Image(systemName: "xmark")
                    .font(.system(size: Self.crossSize, weight: .bold))
                    .foregroundColor(.secondary)
                    .padding(.leading, 4)
                    .padding(.trailing, 8)
                    .frame(minWidth: Self.tap * 0.75, minHeight: Self.tap)
                    .contentShape(Rectangle())
                    .padding(.vertical, Self.overhang)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Remove \(label)")
        }
        .padding(.leading, 8)
        .background(.quaternary, in: Capsule())
    }
}
