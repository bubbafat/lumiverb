import SwiftUI
import PhotosUI
import LumiverbKit

/// Search across every library: words, and the same choices as a library's own
/// search (`FilterPicks`), which stay above what's found.
struct SearchTab: View {
    @ObservedObject var appState: iOSAppState
    /// The tab's own: what's searched for here covers every library, and
    /// leaves the Photos tab's library as it was.
    @ObservedObject var browseState: BrowseState
    @ObservedObject var peopleState: PeopleState
    /// The library open in the Photos tab: where a search by picture looks when the server can't look in them all.
    let openLibraryId: String?

    // M7: similar-by-image state
    @State private var imageSimilarPickedItem: PhotosPickerItem?
    @Environment(\.readsOnly) private var readsOnly
    @State private var imageSimilarSource: UIImage?
    @State private var imageSimilarHits: [SimilarHit] = []
    /// The one library the hits are from, when the server is too old to look in every one.
    @State private var imageSimilarOnlyIn: Library?
    @State private var imageSimilarLoading = false
    @State private var imageSimilarError: String?

    var body: some View {
        VStack(spacing: 0) {
            if imageSimilarSource != nil || imageSimilarLoading || !imageSimilarHits.isEmpty {
                imageSimilarContent
            } else if case .similar(let sourceId) = browseState.mode {
                similarResultsContent(sourceId: sourceId)
            } else {
                FilterPicks(browseState: browseState, people: peopleState.people, client: appState.client,
                            foldsPeople: isNarrowed)
                    .padding(.vertical, 8)
                if isNarrowed {
                    // What the choices above don't show: the words, and what
                    // came with a library's search.
                    FilterChicletBar(browseState: browseState, besides: BrowseFilter.picks)
                    SelectionToolbarView(browseState: browseState, client: appState.client)
                    if browseState.mode == .search { searchResults } else { filtered }
                } else {
                    Spacer(minLength: 0)
                }
            }
        }
        .task { await peopleState.loadIfNeeded() }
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
                        Label("Search with a photo", systemImage: "photo.badge.magnifyingglass")
                    }
                }
            }
        }
        .onChange(of: imageSimilarPickedItem) { _, newItem in
            guard let newItem else { return }
            Task { await runImageSimilarSearch(item: newItem) }
        }
        // A detail tapped in the viewer over these (`searchFiltered`) starts
        // a search by filters: it takes the place of the one by a picture.
        .onChange(of: browseState.filters) { _, filters in
            if filters.hasActiveFilters, imageSimilarSource != nil || !imageSimilarHits.isEmpty {
                clearImageSimilar()
            }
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

    /// Words or filters are on: there's something to show.
    private var isNarrowed: Bool {
        browseState.mode == .search || browseState.filters.hasActiveFilters
    }

    // MARK: - Search results

    @ViewBuilder
    private var searchResults: some View {
        if browseState.isSearching {
            ProgressView("Searching...")
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        } else if browseState.searchResults.isEmpty {
            if let problem = browseState.error { didNotLoad(problem) } else { nothingFound }
        } else {
            SearchResultsGrid(browseState: browseState, client: appState.client) {
                EmptyView()
            }
            .refreshable {
                await browseState.executeSearch()
            }
        }
    }

    // MARK: - Filter results

    /// Filters and no words: by day, in the standard grid.
    @ViewBuilder
    private var filtered: some View {
        if let problem = browseState.libraryChangeError {
            didNotLoad(problem)
        } else if browseState.assets.isEmpty && !browseState.hasMoreAssets {
            nothingFound
        } else {
            MediaGridView(browseState: browseState, client: appState.client) {
                EmptyView()
            }
        }
    }

    private var nothingFound: some View {
        let words = browseState.wordsSearched
        let filtered = browseState.filters.hasActiveFilters
        return ContentUnavailableView {
            Label("Nothing found", systemImage: "magnifyingglass")
        } description: {
            if words.isEmpty {
                Text("Nothing matches these filters.")
            } else {
                Text(filtered ? "Nothing matches “\(words)” with these filters." : "Nothing matches “\(words)”.")
            }
        } actions: {
            if filtered {
                Button("Clear filters") { browseState.filters.clearAll() }
            } else {
                Button("Clear search") { browseState.clearSearchAndFilters() }
            }
        }
    }

    private func didNotLoad(_ problem: String) -> some View {
        ContentUnavailableView {
            Label("Couldn't load the photos", systemImage: "wifi.exclamationmark")
        } description: {
            Text(problem)
        } actions: {
            Button("Try again") {
                Task {
                    if browseState.mode == .search {
                        await browseState.executeSearch()
                    } else {
                        await browseState.refreshCurrent()
                    }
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
                        if !imageSimilarLoading && imageSimilarError == nil { whereLooked }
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
                    ProblemLabel(error, font: .caption)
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
                                .photoButton(spokenPhoto(isVideo: hit.mediaType == "video")) {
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

    /// Every library, as this tab's words; one alone when the server is older than that.
    @ViewBuilder
    private var whereLooked: some View {
        if let library = imageSimilarOnlyIn {
            VStack(alignment: .leading, spacing: 2) {
                Text("Only in “\(library.name)”. Your server needs an update to look in all of them.")
                    .foregroundColor(.secondary)
                Link(ErrorLink.serverUpdateHelp.title, destination: ErrorLink.serverUpdateHelp.url)
            }
            .font(.caption)
        } else if appState.libraries.count > 1 {
            Text("In all your libraries")
                .font(.caption)
                .foregroundColor(.secondary)
        }
    }

    private func clearImageSimilar() {
        imageSimilarPickedItem = nil
        imageSimilarSource = nil
        imageSimilarHits = []
        imageSimilarOnlyIn = nil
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
        imageSimilarLoading = true
        imageSimilarHits = []
        imageSimilarOnlyIn = nil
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
            let open = appState.libraries.first { $0.libraryId == openLibraryId } ?? appState.libraries.first
            let found = try await client.clipsLike(imageB64: imageB64, limit: 30, orOnlyIn: open)
            imageSimilarHits = found.hits
            imageSimilarOnlyIn = found.onlyIn
            if found.hits.isEmpty, appState.libraries.isEmpty {
                imageSimilarError = "There's no library to look in yet."
            }
        } catch {
            imageSimilarError = "Couldn't search with that picture. \(APIError.said(error))"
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
