import SwiftUI

/// Horizontal bar of filter chiclets shown above the grid when any
/// browse filter is active. Each chiclet shows the filter label and
/// an X button to clear it. A "..." menu offers "Clear all" and
/// "Save search as a project".
public struct FilterChicletBar: View {
    @ObservedObject public var browseState: BrowseState
    /// Filters the page shows already, by `ActiveFilter.id`: not said twice.
    private let besides: Set<String>
    public var onSaveSmartCollection: (() -> Void)?

    public init(
        browseState: BrowseState, besides: Set<String> = [], onSaveSmartCollection: (() -> Void)? = nil
    ) {
        self.browseState = browseState
        self.besides = besides
        self.onSaveSmartCollection = onSaveSmartCollection
    }

    public var body: some View {
        let filterChiclets = browseState.filters.activeFilters.filter { !besides.contains($0.id) }
        let hasPath = browseState.selectedPath != nil
        let hasSearch = browseState.mode == .search && !browseState.committedSearchQuery.isEmpty
        let totalCount = filterChiclets.count + (hasPath ? 1 : 0) + (hasSearch ? 1 : 0)

        if totalCount > 0 {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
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

                    Menu {
                        if onSaveSmartCollection != nil {
                            Button {
                                onSaveSmartCollection?()
                            } label: {
                                Label("Save search as a project", systemImage: "wand.and.stars")
                            }
                            Divider()
                        }

                        Button(role: .destructive) {
                            browseState.filters.clearAll()
                            browseState.selectedPath = nil
                        } label: {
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
                .padding(.horizontal, MediaGridLayoutConstants.spacing + 4)
                .padding(.vertical, 6)
            }
            .background(.bar)
        }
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
