import SwiftUI
import LumiverbKit

/// iOS lightbox matching Google Photos: full-screen image, or a video that
/// plays, with top bar (back, date, favorite, menu) and bottom bar (Share,
/// Add to, Trash).
/// Swipe sideways for the next or previous clip: it is dragged in under
/// the finger, a page each (`pages`). Swipe up to reveal metadata details,
/// down to close.
struct iOSLightboxView: View {
    @ObservedObject var browseState: BrowseState
    let client: APIClient?
    @Environment(\.dismiss) private var dismiss
    @Environment(\.closesWithZoom) private var closesWithZoom
    @Environment(\.collectionsState) private var collectionsState
    @Environment(\.cacheBundle) private var cacheBundle
    @State private var addingAssetId: AddingAsset?
    /// The date in the title. It stays while the next clip's details are
    /// on their way, so a swipe doesn't blink it out and back.
    @State private var titleDate: String?
    /// Whether Trash had a place in the bar for the last clip whose details
    /// came. The bar keeps that shape while the next clip's are on their
    /// way, so its buttons stay where they are as photos are swiped through.
    @State private var trashHadPlace = true

    init(browseState: BrowseState, client: APIClient?) {
        self.browseState = browseState
        self.client = client
        _titleDate = State(initialValue: browseState.assetDetail?.takenAt)
    }

    var body: some View {
        ZStack {
            Color.black.ignoresSafeArea()

            VStack(spacing: 0) {
                topBar
                pages
                bottomBar
                    // Over the picture, so it doesn't move as this comes and goes.
                    .overlay(alignment: .top) {
                        NoticeView(browseState: browseState)
                            .alignmentGuide(.top) { $0[.bottom] }
                    }
            }
        }
        // Black behind a photo whatever the app's appearance, as photo
        // viewers are: its bars, and the sheets it opens, are dark with it.
        .preferredColorScheme(.dark)
        .statusBar(hidden: true)
        .gesture(
            DragGesture(minimumDistance: 50)
                .onEnded { value in
                    let horizontal = value.translation.width
                    let vertical = value.translation.height
                    // Sideways is the pages' own: they follow the finger.
                    guard abs(vertical) > abs(horizontal) else { return }
                    // Vertical swipe up to show details
                    if vertical < -100 {
                        showDetails = true
                    }
                    // Down closes it. Where the system's zoom is on, that is
                    // the system's own drag, which follows the finger.
                    if vertical > 100, !closesWithZoom {
                        browseState.closeLightbox()
                        dismiss()
                    }
                }
        )
        .sheet(isPresented: $showDetails) {
            detailsSheet
        }
        // Auto-enable face overlay when the cluster review handed us a
        // face to highlight. Mirrors the macOS LightboxView behavior.
        .onAppear {
            if browseState.pendingHighlightFaceId != nil {
                showFaces = true
            }
        }
        .onChange(of: browseState.pendingHighlightFaceId) { _, newValue in
            if newValue != nil {
                showFaces = true
            }
        }
        .onChange(of: browseState.assetDetail?.assetId) {
            if let detail = browseState.assetDetail { titleDate = detail.takenAt }
        }
        .onChange(of: browseState.isLoadingDetail) { _, loading in
            // Its details never came: not the last clip's date over this one.
            if !loading, browseState.assetDetail == nil { titleDate = nil }
        }
    }

    @State private var showDetails = false

    // MARK: - Top bar

    private var topBar: some View {
        HStack {
            Button {
                browseState.closeLightbox()
                dismiss()
            } label: {
                Image(systemName: "chevron.left")
                    .font(.title3)
                    .foregroundColor(.white)
                    .frame(minWidth: Theme.minTap, minHeight: Theme.minTap, alignment: .leading)
                    .contentShape(Rectangle())
            }
            .accessibilityLabel("Back")

            Spacer()

            if let takenAt = browseState.assetDetail.map(\.takenAt) ?? titleDate {
                VStack(spacing: 2) {
                    Text(formattedDate(takenAt))
                        .font(.subheadline.weight(.medium))
                    Text(formattedTime(takenAt))
                        .font(.caption)
                        .foregroundColor(.secondary)
                }
                .foregroundColor(.white)
                // A narrow phone at a large text size: smaller, not wrapped.
                .lineLimit(1)
                .minimumScaleFactor(0.7)
            }

            Spacer()

            HStack(spacing: 0) {
                // A video's faces are from its frames: nothing to outline here.
                if browseState.assetDetail?.isVideo == true {
                    LoopVideosButton()
                        .foregroundColor(.white)
                } else {
                    Button {
                        showFaces.toggle()
                    } label: {
                        Image(systemName: showFaces ? "face.smiling.inverse" : "face.smiling")
                            .foregroundColor(showFaces ? Theme.accent : .white)
                            .frame(minWidth: Theme.minTap, minHeight: Theme.minTap)
                            .contentShape(Rectangle())
                    }
                    .accessibilityLabel("Faces")
                    .accessibilityAddTraits(showFaces ? .isSelected : [])
                }

                if !readsOnly {
                    Button {
                        var updated = browseState.currentRating
                        updated.favorite.toggle()
                        if updated.favorite { heartTaps += 1 }
                        browseState.currentRating = updated
                        browseState.updateCurrentRating(
                            RatingUpdateBody(favorite: updated.favorite)
                        )
                    } label: {
                        Image(systemName: browseState.currentRating.favorite ? "heart.fill" : "heart")
                            .foregroundColor(browseState.currentRating.favorite ? Theme.favorite : .white)
                            .symbolEffect(.bounce, options: .nonRepeating, value: heartTaps)
                            .frame(minWidth: Theme.minTap, minHeight: Theme.minTap)
                            .contentShape(Rectangle())
                    }
                    .accessibilityLabel("Favorite")
                    .accessibilityAddTraits(browseState.currentRating.favorite ? .isSelected : [])
                }

                Button { showDetails = true } label: {
                    Image(systemName: "ellipsis")
                        .foregroundColor(.white)
                        .frame(minWidth: Theme.minTap, minHeight: Theme.minTap, alignment: .trailing)
                        .contentShape(Rectangle())
                }
                .accessibilityLabel("Details")
            }
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 2)
        .dynamicTypeSize(Theme.barText)
    }

    // MARK: - Image area

    @State private var showFaces = false
    /// Counts the taps that made a favorite: the heart bounces once for each.
    @State private var heartTaps = 0
    @Environment(\.readsOnly) private var readsOnly

    /// The open clip and the ones either side of it, a page each: a swipe
    /// drags the next one in under the finger and lets go of it into
    /// place, as Google Photos does (`PhotoPager`).
    private var pages: some View {
        PhotoPager(
            pages: browseState.lightboxPages,
            open: browseState.selectedAssetId,
            // Swiped to another page: it is the open clip now.
            turned: { browseState.turnLightbox(to: $0) },
            page: { page($0) }
        )
        .task(id: browseState.selectedAssetId) { await loadAhead() }
    }

    /// One clip's page. Only the open one plays a video or outlines
    /// faces: the ones either side are pictures until they're swiped to.
    @ViewBuilder
    private func page(_ id: String) -> some View {
        let detail = id == browseState.selectedAssetId
            ? browseState.assetDetail.flatMap { $0.assetId == id ? $0 : nil }
            : nil
        if let detail, detail.isVideo {
            LightboxVideoPlayerView(
                detail: detail,
                libraryRootPath: nil,
                client: client,
                start: browseState.videoStart
            )
        } else {
            ZStack {
                AuthenticatedImageView(
                    assetId: id,
                    client: client,
                    type: .proxy
                )
                .aspectRatio(contentMode: .fit)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .clipped()

                if showFaces,
                   let detail,
                   let width = detail.width,
                   let height = detail.height {
                    iOSFaceOverlayView(
                        assetId: id,
                        imageWidth: width,
                        imageHeight: height,
                        client: client,
                        browseState: browseState
                    )
                }
            }
        }
    }

    /// Load the pictures either side of the open one, so a swipe drags in
    /// a picture and not a blank page.
    private func loadAhead() async {
        guard let open = browseState.selectedAssetId else { return }
        for id in PhotoPages.ahead(of: open, in: browseState.lightboxPages) {
            if Task.isCancelled { return }
            _ = await ClipPicture.load(assetId: id, type: .proxy, client: client, caches: cacheBundle)
        }
    }

    // MARK: - Bottom bar

    private var bottomBar: some View {
        HStack(spacing: 0) {
            shareButton
            if browseState.canAddToProjects, collectionsState != nil {
                bottomButton("Add to", systemImage: "plus.rectangle.on.folder") {
                    addingAssetId = browseState.selectedAssetId.map(AddingAsset.init)
                }
                .accessibilityLabel("Add to a project")
            }
            let trash = browseState.trashButton
            if trash == .ready || (trash == .waiting && trashHadPlace) {
                bottomButton("Trash", systemImage: "trash", isLoading: browseState.isTrashing) {
                    Task { await browseState.trashOpenClip() }
                }
                .disabled(trash == .waiting)
                .accessibilityLabel("Move to the trash")
            }
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 8)
        .dynamicTypeSize(Theme.barText)
        .onChange(of: browseState.trashButton, initial: true) { _, now in
            if now != .waiting { trashHadPlace = now == .ready }
        }
        .sheet(item: $addingAssetId) { adding in
            if let collectionsState {
                AddToCollectionSheet(collectionsState: collectionsState, assetIds: [adding.id]) {
                    browseState.notice = Notice($0)
                }
            }
        }
        .alert(
            "Move to the trash?",
            isPresented: Binding(
                get: { browseState.trashAsk != nil },
                set: { if !$0 { browseState.trashAsk = nil } }
            ),
            presenting: browseState.trashAsk
        ) { _ in
            Button("Move to the trash", role: .destructive) {
                Task { await browseState.trashOpenClip(removeFromProjects: true) }
            }
            Button("Cancel", role: .cancel) {}
        } message: { usage in
            Text(usage.question)
        }
    }

    /// Sends a link to the clip, whatever it is: a photo, a video, a raw file.
    @ViewBuilder
    private var shareButton: some View {
        if let link = browseState.openClipLink {
            ShareLink(item: link) { bottomLabel("Share", systemImage: "square.and.arrow.up") }
                .accessibilityLabel("Share a link")
        } else {
            bottomButton("Share", systemImage: "square.and.arrow.up") {}
                .disabled(true)
        }
    }

    private func bottomButton(
        _ label: String,
        systemImage: String,
        isLoading: Bool = false,
        action: @escaping () -> Void
    ) -> some View {
        Button(action: action) { bottomLabel(label, systemImage: systemImage, isLoading: isLoading) }
    }

    private func bottomLabel(_ label: String, systemImage: String, isLoading: Bool = false) -> some View {
        VStack(spacing: 4) {
            if isLoading {
                ProgressView()
                    .controlSize(.small)
                    .frame(height: 22)
            } else {
                Image(systemName: systemImage)
                    .font(.title3)
            }
            Text(label)
                .font(.caption2)
        }
        .foregroundColor(.white)
        .frame(maxWidth: .infinity, minHeight: Theme.minTap)
        .contentShape(Rectangle())
    }

    // MARK: - Details sheet (pull-up)

    /// Find the matched search snippet for the currently-open asset.
    /// When the user opens the lightbox from a search result, this
    /// returns the BM25-matched description fragment that surfaced
    /// under the cell — the literal "why did this come back?" line.
    /// Empty when not in search mode or when the matched hit had no
    /// snippet (asset hits don't get one server-side today).
    private var currentSearchSnippet: String? {
        guard case .search = browseState.mode else { return nil }
        guard let assetId = browseState.selectedAssetId else { return nil }
        guard let hit = browseState.searchResults.first(where: { $0.assetId == assetId }) else {
            return nil
        }
        if let s = hit.snippet, !s.isEmpty { return s }
        if !hit.description.isEmpty { return hit.description }
        return nil
    }

    private var detailsSheet: some View {
        NavigationStack {
            List {
                if let detail = browseState.assetDetail {
                    // When opened from a search result, show the matched
                    // snippet at the very top so the "what did this match?"
                    // question has the same answer in the cell caption and
                    // in the details. Especially important for videos,
                    // where detail.aiDescription is empty (video AI runs
                    // per-scene, not per-asset) and the only useful
                    // description IS the matched scene's snippet. The
                    // matched terms are highlighted so the user can see
                    // *which* word fired the BM25 hit.
                    if let snippet = currentSearchSnippet {
                        let terms = tokenizeSearchQuery(browseState.committedSearchQuery)
                        Section("Match") {
                            Text(highlightSearchTerms(in: snippet, terms: terms))
                                .font(.subheadline)
                                .foregroundColor(.primary)
                        }
                    }

                    Section {
                        if let takenAt = detail.takenAt {
                            Label(formatFullDateTime(takenAt), systemImage: "calendar")
                        }
                        if let desc = detail.aiDescription, !desc.isEmpty {
                            Text(desc)
                                .font(.subheadline)
                                .foregroundColor(.secondary)
                        }
                    }

                    Section("Details") {
                        if let dims = detail.dimensionsDescription {
                            Label(dims, systemImage: "aspectratio")
                        }
                        if let camera = detail.cameraDescription {
                            Label(camera, systemImage: "camera")
                        }
                        if let lens = detail.lensModel {
                            Label(lens, systemImage: "camera.aperture")
                        }
                        if let iso = detail.iso {
                            Label("ISO \(iso)", systemImage: "dial.low")
                        }
                        if let aperture = detail.aperture {
                            Label("f/\(String(format: "%.1f", aperture))", systemImage: "f.circle")
                        }
                        if let exposure = detail.exposureDescription {
                            Label(exposure, systemImage: "timer")
                        }
                        if let focal = detail.focalLength {
                            Label("\(String(format: "%.0f", focal))mm", systemImage: "scope")
                        }
                    }

                    if let tags = detail.aiTags, !tags.isEmpty {
                        Section("Tags") {
                            ChicletFlowLayout(spacing: 6) {
                                ForEach(tags, id: \.self) { tag in
                                    Text(tag)
                                        .font(.caption)
                                        .padding(.horizontal, 10)
                                        .padding(.vertical, 5)
                                        .background(Theme.placeholder)
                                        .cornerRadius(12)
                                }
                            }
                        }
                    }

                    if let ocrText = detail.ocrText, !ocrText.isEmpty {
                        Section("Text in Image") {
                            Text(ocrText)
                                .font(.caption)
                                .foregroundColor(.secondary)
                        }
                    }

                    Section {
                        Label(detail.filename, systemImage: "doc")
                        Label(detail.relPath, systemImage: "folder")
                            .font(.caption)
                            .foregroundColor(.secondary)
                    }
                } else if browseState.isLoadingDetail {
                    ProgressView()
                        .frame(maxWidth: .infinity)
                }
            }
            .navigationTitle("Details")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("Done") { showDetails = false }
                }
            }
        }
        .presentationDetents([.medium, .large])
        .solidSheet()
    }

    // MARK: - Date formatting

    private func formattedDate(_ iso: String) -> String {
        takenAtText(iso, date: .medium, time: .none) ?? iso
    }

    private func formattedTime(_ iso: String) -> String {
        takenAtText(iso, date: .none, time: .short) ?? ""
    }

    private func formatFullDateTime(_ iso: String) -> String {
        takenAtText(iso, date: .long, time: .short) ?? iso
    }
}

// MARK: - Flow layout for tags

/// True flow layout: places each subview left-to-right and wraps to a
/// new line when the next subview would overflow the proposed width.
/// Replaces an earlier `LazyVGrid(.adaptive)` hack that wasted space
/// on short tags and clipped long ones — adaptive grid columns are
/// fixed width per row, which is the wrong shape for variable-width
/// chiclets. This honors each subview's `sizeThatFits(.unspecified)`.
private struct ChicletFlowLayout: Layout {
    var spacing: CGFloat = 6

    func sizeThatFits(
        proposal: ProposedViewSize,
        subviews: Subviews,
        cache: inout ()
    ) -> CGSize {
        let maxWidth = proposal.width ?? .infinity
        var rowWidth: CGFloat = 0
        var rowHeight: CGFloat = 0
        var totalHeight: CGFloat = 0
        var totalWidth: CGFloat = 0

        for subview in subviews {
            let size = subview.sizeThatFits(.unspecified)
            // Wrap if adding this subview would overflow the row.
            if rowWidth > 0 && rowWidth + spacing + size.width > maxWidth {
                totalHeight += rowHeight + spacing
                totalWidth = max(totalWidth, rowWidth)
                rowWidth = size.width
                rowHeight = size.height
            } else {
                rowWidth += (rowWidth > 0 ? spacing : 0) + size.width
                rowHeight = max(rowHeight, size.height)
            }
        }
        totalHeight += rowHeight
        totalWidth = max(totalWidth, rowWidth)
        return CGSize(width: totalWidth, height: totalHeight)
    }

    func placeSubviews(
        in bounds: CGRect,
        proposal: ProposedViewSize,
        subviews: Subviews,
        cache: inout ()
    ) {
        let maxWidth = bounds.width
        var x = bounds.minX
        var y = bounds.minY
        var rowHeight: CGFloat = 0

        for subview in subviews {
            let size = subview.sizeThatFits(.unspecified)
            // Wrap to next row if this subview won't fit on the current row.
            if x > bounds.minX && x + size.width > bounds.minX + maxWidth {
                x = bounds.minX
                y += rowHeight + spacing
                rowHeight = 0
            }
            subview.place(
                at: CGPoint(x: x, y: y),
                anchor: .topLeading,
                proposal: ProposedViewSize(size)
            )
            x += size.width + spacing
            rowHeight = max(rowHeight, size.height)
        }
    }
}

/// The clip the Add to sheet is for, whatever is open behind it.
private struct AddingAsset: Identifiable {
    let id: String
}
