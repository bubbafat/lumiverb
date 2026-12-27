import SwiftUI
import LumiverbKit

/// "Favorites" virtual collection — a grid of every favorited photo
/// across all libraries. It has a list of its own (`FavoritesState`), so it
/// doesn't have to mutate the shared `BrowseState`'s browse filters. Tapping a thumbnail opens the shared lightbox via
/// `browseState.loadAssetDetail`, the same way the cluster review
/// per-face flow does.
///
/// Selection: same model as Photos / PersonDetailView /
/// CollectionDetailView — uses `browseState.selectedAssetIds` so the
/// shared `SelectionToolbarView` works without modification, and the
/// selection is cleared on disappear so it doesn't leak across tabs.
struct FavoritesView: View {
    @ObservedObject var appState: iOSAppState
    @ObservedObject var browseState: BrowseState

    @StateObject private var favorites = FavoritesState()

    var body: some View {
        VStack(spacing: 0) {
            if browseState.isSelecting {
                SelectionToolbarView(
                    browseState: browseState,
                    client: appState.client,
                    nameToShare: "Favorites",
                    onBatchUpdated: {
                        // Refetch after batch favorite/unfavorite so
                        // unfavorited items immediately drop out of
                        // the favorites grid.
                        Task { await loadFavorites() }
                    }
                )
                Divider()
            }
            content
        }
        .navigationTitle("Favorites")
        .navigationBarTitleDisplayMode(.inline)
        .onAppear {
            // Refresh on every appearance, not just first task — so
            // unfavoriting from the lightbox and tapping back is
            // reflected immediately.
            Task { await loadFavorites() }
        }
        .onChange(of: browseState.selectedAssetId) { oldValue, newValue in
            // Lightbox is presented over MainTabView's fullScreenCover,
            // so this view doesn't disappear/reappear when it opens.
            // When the lightbox closes (selectedAssetId nil → after a
            // possible favorite toggle), refetch so unfavorited items
            // disappear from the grid immediately.
            if oldValue != nil && newValue == nil {
                Task { await loadFavorites() }
            }
        }
        .onChange(of: browseState.trashedIds) { before, now in
            // Back out of the trash after the grid was loaded without it.
            if !now.isSuperset(of: before) { Task { await loadFavorites() } }
        }
        .refreshable {
            await loadFavorites()
        }
        .onDisappear {
            if browseState.isSelecting {
                browseState.clearSelection()
            }
        }
    }

    @ViewBuilder
    private var content: some View {
        let items = favorites.items
        if favorites.isLoading && items.isEmpty {
            ProgressView()
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        } else if items.isEmpty, let error = favorites.error {
            DidNotLoad(error) { await loadFavorites() }
                .frame(maxHeight: .infinity)
        } else if items.isEmpty {
            ContentUnavailableView(
                "No Favorites Yet",
                systemImage: "star",
                description: Text("Tap the star in the lightbox to favorite a photo.")
            )
        } else {
            DateGroupedGrid(
                browseState: browseState,
                items: items,
                client: appState.client,
                dateString: { $0.takenAt },
                assetId: { $0.assetId },
                isVideo: { $0.isVideo },
                seconds: { $0.durationSec },
                shape: { $0.aspectRatio },
                isLoading: favorites.isLoading,
                listed: listed,
                chooseDay: { day in
                    browseState.selectDay(
                        day.assetIds, day: day.dateISO, isWhole: listed.isWhole(day.dateISO),
                        of: LeafFilter(type: "favorite", value: "yes"))
                },
                onTap: { item in
                    // Next and previous walk the favorites.
                    browseState.displayedAssetIdsOverride = idsAsShownByDate(
                        items, dateString: \.takenAt, assetId: \.assetId)
                    Task { await browseState.showInLightbox(item.assetId) }
                }
            )
        }
    }

    private var listed: DaysListed {
        favorites.hasMore ? .upTo(favorites.items.last?.takenAt.map { String($0.prefix(10)) } ?? "") : .all
    }

    private func loadFavorites() async {
        guard let client = appState.client else { return }
        browseState.listed(await favorites.load(client))
        // Those shown may be out of date, or not all of them.
        if let error = favorites.error, !favorites.items.isEmpty {
            browseState.notice = Notice(error, isProblem: true)
        }
    }
}
