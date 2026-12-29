import SwiftUI

/// Toolbar that appears above the grid when assets are selected.
/// Shows selection count and batch operation buttons.
public struct SelectionToolbarView: View {
    @ObservedObject public var browseState: BrowseState
    public let client: APIClient?
    /// Optional callback fired after a successful batch update
    /// (favorite/unfavorite, color, etc). Hosting views that derive
    /// their item list from a server query — e.g. FavoritesView
    /// fetching `f=favorite:yes` — pass a reload closure here so
    /// the grid reflects the mutation immediately. Views that read
    /// directly from `browseState.assets` don't need it.
    public let onBatchUpdated: (() -> Void)?
    /// What a project of what's selected is called, to begin with: the name of
    /// what's on screen. Nil in a library's photos: the days they were taken.
    public let nameToShare: String?

    @Environment(\.collectionsState) private var collectionsState
    @State private var showAddToCollection = false
    @State private var isSharing = false
    @State private var batchRating = Rating.empty
    /// Counts the favorites saved from here: the heart bounces once for each.
    @State private var favoriteSaves = 0

    #if os(iOS)
    // Each control is a finger wide (`finger()`), so little goes between them.
    private static let gap: CGFloat = 2
    private static let ratingGap: CGFloat = 0
    private static let edge: CGFloat = 2
    /// Room either side of a dividing line, and after the count.
    private static let lineRoom: CGFloat = 6

    /// A menu draws its icons in the tint, whatever color they're given.
    /// A picture that carries its own color keeps it.
    private static func dot(_ color: Color) -> UIImage {
        (UIImage(systemName: "circle.fill") ?? UIImage()).withTintColor(UIColor(color), renderingMode: .alwaysOriginal)
    }
    #else
    private static let gap: CGFloat = 12
    private static let ratingGap: CGFloat = 8
    private static let edge: CGFloat = 8
    private static let lineRoom: CGFloat = 0
    #endif

    public init(
        browseState: BrowseState,
        client: APIClient?,
        nameToShare: String? = nil,
        onBatchUpdated: (() -> Void)? = nil
    ) {
        self.browseState = browseState
        self.client = client
        self.nameToShare = nameToShare
        self.onBatchUpdated = onBatchUpdated
    }

    public var body: some View {
        if browseState.isSelecting || !browseState.selectedAssetIds.isEmpty {
            let chosen = browseState.selectedAssetIds.count
            HStack(spacing: Self.gap) {
                // Compact X to clear the selection. The previous
                // "Deselect All" text button rendered awkwardly on
                // narrow iPhone screens (label wrapped vertically and
                // ate half the toolbar).
                Button {
                    browseState.clearSelection()
                } label: {
                    Image(systemName: "xmark.circle.fill")
                        .font(.title3)
                        .foregroundColor(.secondary)
                        .finger()
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Stop selecting")

                Text(chosen == 0 ? "Select photos" : "\(chosen)")
                    .font(.subheadline.weight(.semibold))
                    .accessibilityLabel(chosen == 0 ? "Select photos" : "\(chosen) selected")
                    .lineLimit(1)
                    .fixedSize()

                // The rest of a day chosen whole is on its way: acting now
                // would act on part of it.
                if browseState.isCompletingSelection {
                    ProgressView()
                        .controlSize(.small)
                        .accessibilityLabel("Loading the rest of the day")
                }

                if chosen > 0 {
                    Group {
                        Divider().frame(height: 20).padding(.horizontal, Self.lineRoom)

                        // Batch rating
                        batchRatingControls

                        if collectionsState != nil && browseState.canAddToProjects {
                            Divider().frame(height: 20).padding(.horizontal, Self.lineRoom)

                            Button {
                                showAddToCollection = true
                            } label: {
                                Image(systemName: "folder.badge.plus")
                                    .font(.title3)
                                    .finger()
                            }
                            .buttonStyle(.plain)
                            .accessibilityLabel("Add to a project")
                        }

                        // More than one goes as a project, which takes an
                        // editor to make.
                        if chosen == 1 || browseState.canAddToProjects {
                            Button {
                                isSharing = true
                            } label: {
                                Image(systemName: "square.and.arrow.up")
                                    .font(.title3)
                                    .finger()
                            }
                            .buttonStyle(.plain)
                            .accessibilityLabel("Share")
                        }
                    }
                    .disabled(browseState.isCompletingSelection)
                    .opacity(browseState.isCompletingSelection ? 0.4 : 1)
                }

                Spacer()
            }
            .padding(.horizontal, MediaGridLayoutConstants.spacing + 4)
            .padding(.vertical, Self.edge)
            .dynamicTypeSize(Theme.barText)
            .background(.bar)
            .sheet(isPresented: $showAddToCollection) {
                if let cs = collectionsState {
                    AddToCollectionSheet(
                        collectionsState: cs,
                        assetIds: Array(browseState.selectedAssetIds),
                        onDone: { browseState.notice = Notice($0) }
                    )
                }
            }
            .sharesSelected($isSharing, browseState: browseState, client: client, name: nameToShare)
            #if os(macOS)
            .onKeyPress(.escape) {
                browseState.clearSelection()
                return .handled
            }
            .onKeyPress(characters: .init(charactersIn: "aA")) { press in
                // Cmd+A selects all
                if press.modifiers.contains(.command) {
                    browseState.selectAll()
                    return .handled
                }
                return .ignored
            }
            #endif
        }
    }

    // MARK: - Batch rating controls

    /// Stateful favorite indicator: nil = unknown, true = all selected
    /// are favorited (the heart is filled), false = none/mixed
    /// (icon shows outline). Updated by `refreshFavoriteState` when
    /// the selection changes and after a successful batch toggle.
    @State private var allFavorited: Bool = false

    @ViewBuilder
    private var batchRatingControls: some View {
        HStack(spacing: Self.ratingGap) {
            // Favorite toggle. Tap inspects the current state of the
            // selection and flips it: if every selected asset is
            // already favorited we unfavorite all, otherwise we
            // favorite all. Mirrors the photo viewer's heart button's
            // toggle semantics for the multi-selection case.
            Button {
                Task { await toggleFavorite() }
            } label: {
                Image(systemName: allFavorited ? "heart.fill" : "heart")
                    .font(.title3)
                    .foregroundColor(allFavorited ? Theme.favorite : .primary)
                    .symbolEffect(.bounce, options: .nonRepeating, value: favoriteSaves)
                    .finger()
            }
            .buttonStyle(.plain)
            .help(allFavorited ? "Unfavorite selected" : "Favorite selected")
            .accessibilityLabel(allFavorited ? "Remove from favorites" : "Favorite")
            .task(id: browseState.selectedAssetIds) {
                await refreshFavoriteState()
            }

            #if os(iOS)
            // A menu on a phone: six dots a few points apart are easy to
            // miss with a finger, and a miss labels every chosen photo.
            Menu {
                ForEach(ColorLabel.allCases, id: \.self) { label in
                    Button { setColor(.set(label)) } label: {
                        Label {
                            Text(label.rawValue.capitalized)
                        } icon: {
                            Image(uiImage: Self.dot(colorForLabel(label)))
                        }
                    }
                }
                Divider()
                Button { setColor(.clear) } label: {
                    Label("No Color", systemImage: "circle.slash")
                }
            } label: {
                Image(systemName: "tag")
                    .font(.title3)
                    .foregroundStyle(Color.primary)
                    .finger()
            }
            .accessibilityLabel("Color label")
            #else
            // Color swatches
            ForEach(ColorLabel.allCases, id: \.self) { label in
                Button { setColor(.set(label)) } label: {
                    Circle()
                        .fill(colorForLabel(label))
                        .frame(width: 14, height: 14)
                }
                .buttonStyle(.plain)
                .help(label.rawValue.capitalized)
                .accessibilityLabel(label.rawValue.capitalized)
            }
            #endif
        }
    }

    /// Gives every chosen photo a color label, or takes theirs away. A save
    /// that fails says so: it used to fail without a word.
    private func setColor(_ change: ColorChange) {
        let ids = Array(browseState.selectedAssetIds)
        Task {
            do {
                _ = try await client?.batchUpdateRatings(body: BatchRatingUpdateBody(assetIds: ids, color: change))
                onBatchUpdated?()
            } catch {
                browseState.notice = Notice("Couldn't save the color: \(APIError.said(error))", isProblem: true)
            }
        }
    }

    private func colorForLabel(_ label: ColorLabel) -> Color {
        switch label {
        case .red: return .red
        case .orange: return .orange
        case .yellow: return .yellow
        case .green: return .green
        case .blue: return .blue
        case .purple: return .purple
        }
    }

    /// Look up the favorite state of every selected asset and update
    /// `allFavorited` so the toolbar icon shows the right fill.
    /// Triggered on selection changes via `.task(id:)`.
    private func refreshFavoriteState() async {
        guard let client else {
            allFavorited = false
            return
        }
        let ids = Array(browseState.selectedAssetIds)
        guard !ids.isEmpty else {
            allFavorited = false
            return
        }
        do {
            let ratings = try await client.lookupRatings(assetIds: ids)
            allFavorited = ids.allSatisfy { ratings[$0]?.favorite == true }
        } catch {
            allFavorited = false
        }
    }

    /// Toggle favorite for all selected assets. Inspects the current
    /// state and writes the opposite — if every selected asset is
    /// already favorited, unfavorites all. Otherwise favorites all.
    private func toggleFavorite() async {
        guard let client else { return }
        let ids = Array(browseState.selectedAssetIds)
        guard !ids.isEmpty else { return }
        let target = !allFavorited
        let body = BatchRatingUpdateBody(assetIds: ids, favorite: target)
        do {
            _ = try await client.batchUpdateRatings(body: body)
        } catch {
            browseState.notice = Notice("Couldn't save the favorite: \(APIError.said(error))", isProblem: true)
            return
        }
        // Saved: flip locally so the icon shows it at once.
        // refreshFavoriteState() runs only when the selection changes.
        allFavorited = target
        if target { favoriteSaves += 1 }
        onBatchUpdated?()
    }
}
