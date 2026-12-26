import SwiftUI
import PhotosUI
import LumiverbKit

/// Search tab with face circles, search bar, and results.
/// Matches Google Photos search layout: face row at top, search bar,
/// recent searches, then results grouped by relevance.
struct SearchTab: View {
    @ObservedObject var appState: iOSAppState
    /// The tab's own: what's searched for here covers every library, and
    /// leaves the Photos tab's library as it was.
    @ObservedObject var browseState: BrowseState
    @ObservedObject var peopleState: PeopleState
    /// The library open in the Photos tab: a search by picture needs one.
    let openLibraryId: String?

    // M7: similar-by-image state
    @State private var imageSimilarPickedItem: PhotosPickerItem?
    @Environment(\.readsOnly) private var readsOnly
    @State private var imageSimilarSource: UIImage?
    @State private var imageSimilarHits: [SimilarHit] = []
    @State private var imageSimilarLoading = false
    @State private var imageSimilarError: String?

    var body: some View {
        VStack(spacing: 0) {
            if imageSimilarSource != nil || imageSimilarLoading || !imageSimilarHits.isEmpty {
                imageSimilarContent
            } else if browseState.mode == .search || browseState.isSearching {
                searchResultsContent
            } else if browseState.filters.hasActiveFilters {
                filteredContent
            } else if case .similar(let sourceId) = browseState.mode {
                similarResultsContent(sourceId: sourceId)
            } else {
                searchHomeContent
            }
        }
        .navigationTitle("Search")
        .toolbar {
            // Searching by a photo of your own sends it (POST): not in the demo.
            if !readsOnly {
                ToolbarItem(placement: .topBarTrailing) {
                    PhotosPicker(
                        selection: $imageSimilarPickedItem,
                        matching: .images,
                        photoLibrary: .shared()
                    ) {
                        Image(systemName: "photo.badge.magnifyingglass")
                    }
                }
            }
        }
        .onChange(of: imageSimilarPickedItem) { _, newItem in
            guard let newItem else { return }
            Task { await runImageSimilarSearch(item: newItem) }
        }
        .searchable(
            text: $browseState.searchQuery,
            placement: .navigationBarDrawer(displayMode: .always),
            prompt: "Search photos"
        )
        .onSubmit(of: .search) {
            browseState.personSuggestions = []
            Task { await browseState.performSearch() }
        }
        .onChange(of: browseState.searchQuery) { _, newValue in
            if newValue.isEmpty {
                if browseState.committedSearchQuery.isEmpty {
                    browseState.clearSearch()
                }
                browseState.personSuggestions = []
            } else {
                browseState.debouncedPersonSearch(query: newValue)
            }
        }
        .searchSuggestions {
            personSuggestions
        }
        .onDisappear {
            if browseState.isSelecting { browseState.clearSelection() }
        }
        // The lightbox is presented by MainTabView, on this tab.
    }

    // MARK: - Search home (no active search)

    @ViewBuilder
    private var searchHomeContent: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                // Face circles row
                if !peopleState.people.isEmpty {
                    faceCirclesRow
                }

                if browseState.isSearching {
                    ProgressView("Searching...")
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                        .padding(.top, 60)
                }
            }
            .padding(.top, 8)
        }
        .task {
            await peopleState.loadIfNeeded()
        }
    }

    // MARK: - Face circles

    private var faceCirclesRow: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("People")
                .font(.headline)
                .padding(.horizontal)

            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 16) {
                    ForEach(peopleState.people) { person in
                        Button {
                            browseState.filterByPerson(person)
                        } label: {
                            VStack(spacing: 6) {
                                FaceThumbnailView(
                                    faceId: person.representativeFaceId,
                                    client: appState.client
                                )
                                .frame(width: 64, height: 64)
                                .clipShape(Circle())

                                Text(person.displayName)
                                    .font(.caption2)
                                    .foregroundColor(.secondary)
                                    .lineLimit(1)
                                    .frame(width: 64)
                            }
                        }
                        .buttonStyle(.plain)
                    }
                }
                .padding(.horizontal)
            }
        }
    }

    // MARK: - Search results

    @ViewBuilder
    private var searchResultsContent: some View {
        VStack(spacing: 0) {
            FilterChicletBar(browseState: browseState)
            SelectionToolbarView(browseState: browseState, client: appState.client)
            if browseState.isSearching {
                ProgressView("Searching...")
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if browseState.searchResults.isEmpty {
                ContentUnavailableView.search(text: browseState.committedSearchQuery)
            } else {
                SearchResultsGrid(browseState: browseState, client: appState.client) {
                    EmptyView()
                }
                .refreshable {
                    await browseState.executeSearch()
                }
            }
        }
    }

    // MARK: - Filter results

    /// The photos of a person (tapped from the face circles), or with the
    /// filters a library's search came with: no words, so by day in the
    /// standard grid.
    @ViewBuilder
    private var filteredContent: some View {
        VStack(spacing: 0) {
            FilterChicletBar(browseState: browseState)
            SelectionToolbarView(browseState: browseState, client: appState.client)
            if let problem = browseState.libraryChangeError {
                ContentUnavailableView {
                    Label("Couldn't load the photos", systemImage: "wifi.exclamationmark")
                } description: {
                    Text(problem)
                } actions: {
                    Button("Try again") { Task { await browseState.refreshCurrent() } }
                }
            } else if browseState.assets.isEmpty && !browseState.hasMoreAssets {
                ContentUnavailableView("Nothing found", systemImage: "magnifyingglass")
            } else {
                MediaGridView(browseState: browseState, client: appState.client) {
                    EmptyView()
                }
            }
        }
    }

    @ViewBuilder
    private func similarResultsContent(sourceId: String) -> some View {
        if browseState.isFindingSimilar {
            ProgressView("Finding similar...")
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        } else if browseState.similarResults.isEmpty {
            ContentUnavailableView(
                "No Similar Photos",
                systemImage: "square.stack.3d.up"
            )
        } else {
            SimilarResultsGrid(
                browseState: browseState,
                sourceAssetId: sourceId,
                client: appState.client
            ) {
                EmptyView()
            }
        }
    }

    // MARK: - Person suggestions

    @ViewBuilder
    private var personSuggestions: some View {
        if !browseState.personSuggestions.isEmpty {
            Section("People") {
                ForEach(browseState.personSuggestions) { person in
                    Button {
                        browseState.filterByPerson(person)
                    } label: {
                        HStack(spacing: 8) {
                            FaceThumbnailView(
                                faceId: person.representativeFaceId,
                                client: appState.client
                            )
                            .frame(width: 28, height: 28)
                            .clipShape(Circle())
                            VStack(alignment: .leading, spacing: 1) {
                                Text(person.displayName)
                                Text("\(person.faceCount) photos")
                                    .font(.caption2)
                                    .foregroundColor(.secondary)
                            }
                        }
                    }
                }
            }
        }
    }

    // MARK: - M7: similar-by-image

    @ViewBuilder
    private var imageSimilarContent: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                HStack(spacing: 12) {
                    if let source = imageSimilarSource {
                        Image(uiImage: source)
                            .resizable()
                            .aspectRatio(contentMode: .fill)
                            .frame(width: 80, height: 80)
                            .clipShape(RoundedRectangle(cornerRadius: 8))
                    }
                    VStack(alignment: .leading, spacing: 4) {
                        Text("Similar to")
                            .font(.caption)
                            .foregroundColor(.secondary)
                        Text(imageSimilarLoading
                             ? "Searching..."
                             : "\(imageSimilarHits.count) result\(imageSimilarHits.count == 1 ? "" : "s")")
                            .font(.subheadline.weight(.medium))
                    }
                    Spacer()
                    Button {
                        clearImageSimilar()
                    } label: {
                        Image(systemName: "xmark.circle.fill")
                            .font(.title2)
                            .foregroundColor(.secondary)
                    }
                }
                .padding(.horizontal, 16)
                .padding(.top, 8)

                if let error = imageSimilarError {
                    Text(error)
                        .font(.caption)
                        .foregroundColor(.red)
                        .copiesWhenHeld(error)
                        .padding(.horizontal, 16)
                }

                if imageSimilarLoading {
                    ProgressView()
                        .frame(maxWidth: .infinity)
                        .padding(.top, 40)
                } else if imageSimilarHits.isEmpty && imageSimilarSource != nil {
                    ContentUnavailableView(
                        "No Similar Photos",
                        systemImage: "square.stack.3d.up",
                        description: Text("Nothing close enough was found")
                    )
                    .padding(.top, 40)
                } else {
                    let columns = [
                        GridItem(.flexible(), spacing: 2),
                        GridItem(.flexible(), spacing: 2),
                        GridItem(.flexible(), spacing: 2),
                    ]
                    LazyVGrid(columns: columns, spacing: 2) {
                        ForEach(browseState.inSight(imageSimilarHits, id: \.assetId)) { hit in
                            Color.clear
                                .aspectRatio(1, contentMode: .fit)
                                .overlay(
                                    AuthenticatedImageView(
                                        assetId: hit.assetId,
                                        client: appState.client,
                                        type: .thumbnail
                                    )
                                )
                                .clipped()
                                .onTapGesture {
                                    browseState.displayedAssetIdsOverride = imageSimilarHits.map(\.assetId)
                                    Task { await browseState.showInLightbox(hit.assetId) }
                                }
                        }
                    }
                    .padding(.horizontal, 2)
                }
            }
        }
    }

    private func clearImageSimilar() {
        imageSimilarPickedItem = nil
        imageSimilarSource = nil
        imageSimilarHits = []
        imageSimilarError = nil
        imageSimilarLoading = false
    }

    /// Loads the picked photo and asks the server for clips like it
    /// (POST /v1/similar/search-by-image): the server embeds it with CLIP,
    /// the model the scheduler indexes every photo with, and looks for the
    /// faces in it too, so clips with the same people come up as well as
    /// clips that look like it. The photo goes downscaled to 768px on its
    /// long edge as JPEG: enough for both, and a bounded upload.
    private func runImageSimilarSearch(item: PhotosPickerItem) async {
        guard let client = appState.client else { return }
        // Pick a library: prefer the currently selected one, fall back
        // to the first available. The endpoint requires a library_id.
        let libraryId: String
        if let openLibraryId {
            libraryId = openLibraryId
        } else if let first = appState.libraries.first {
            libraryId = first.libraryId
        } else {
            imageSimilarError = "No library available"
            return
        }

        imageSimilarLoading = true
        imageSimilarHits = []
        imageSimilarError = nil
        defer { imageSimilarLoading = false }

        do {
            guard let data = try await item.loadTransferable(type: Data.self),
                  let uiImage = UIImage(data: data) else {
                imageSimilarError = "Couldn't load image"
                return
            }
            // Show a downscaled preview at the top of the results.
            imageSimilarSource = downscaleImage(uiImage, maxDimension: 512)

            guard let imageB64 = downscaleImage(uiImage, maxDimension: 768)
                .jpegData(compressionQuality: 0.85)?
                .base64EncodedString() else {
                imageSimilarError = "Couldn't read image"
                return
            }
            let request = ImageSimilarityRequest(libraryId: libraryId, imageB64: imageB64, limit: 30)
            let response: ImageSimilarityResponse = try await client.post(
                "/v1/similar/search-by-image",
                body: request
            )
            imageSimilarHits = response.hits
        } catch {
            imageSimilarError = "Search failed: \(error.localizedDescription)"
        }
    }

    private func downscaleImage(_ image: UIImage, maxDimension: CGFloat) -> UIImage {
        let size = image.size
        let longEdge = max(size.width, size.height)
        guard longEdge > maxDimension else { return image }
        let scale = maxDimension / longEdge
        let newSize = CGSize(width: size.width * scale, height: size.height * scale)
        let format = UIGraphicsImageRendererFormat()
        format.scale = 1
        let renderer = UIGraphicsImageRenderer(size: newSize, format: format)
        return renderer.image { _ in
            image.draw(in: CGRect(origin: .zero, size: newSize))
        }
    }
}
