import SwiftUI
import LumiverbKit

/// iOS lightbox matching Google Photos: full-screen image, or a video that
/// plays, with top bar (back, date, favorite, menu) and bottom bar (Share,
/// Add to, Trash).
/// Swipe up to reveal metadata details below the image.
struct iOSLightboxView: View {
    @ObservedObject var browseState: BrowseState
    let client: APIClient?
    @Environment(\.dismiss) private var dismiss
    @Environment(\.collectionsState) private var collectionsState
    @State private var addingAssetId: AddingAsset?

    var body: some View {
        ZStack {
            Color.black.ignoresSafeArea()

            VStack(spacing: 0) {
                topBar
                Spacer(minLength: 0)
                imageArea
                Spacer(minLength: 0)
                bottomBar
                    // Over the picture, so it doesn't move as this comes and goes.
                    .overlay(alignment: .top) {
                        NoticeView(browseState: browseState)
                            .alignmentGuide(.top) { $0[.bottom] }
                    }
            }
        }
        .statusBar(hidden: true)
        .gesture(
            DragGesture(minimumDistance: 50)
                .onEnded { value in
                    let horizontal = value.translation.width
                    let vertical = value.translation.height
                    // Horizontal swipe for prev/next
                    if abs(horizontal) > abs(vertical) {
                        if horizontal < -50 {
                            browseState.navigateLightbox(direction: 1)
                        } else if horizontal > 50 {
                            browseState.navigateLightbox(direction: -1)
                        }
                    }
                    // Vertical swipe up to show details
                    if vertical < -100 {
                        showDetails = true
                    }
                    // Vertical swipe down to dismiss
                    if vertical > 100 {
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
            }

            Spacer()

            if let detail = browseState.assetDetail, let takenAt = detail.takenAt {
                VStack(spacing: 2) {
                    Text(formattedDate(takenAt))
                        .font(.subheadline.weight(.medium))
                    Text(formattedTime(takenAt))
                        .font(.caption)
                        .foregroundColor(.secondary)
                }
                .foregroundColor(.white)
            }

            Spacer()

            HStack(spacing: 16) {
                // A video's faces are from its frames: nothing to outline here.
                if browseState.assetDetail?.isVideo != true {
                    Button {
                        showFaces.toggle()
                    } label: {
                        Image(systemName: showFaces ? "face.smiling.inverse" : "face.smiling")
                            .foregroundColor(showFaces ? .accentColor : .white)
                    }
                }

                if !readsOnly {
                    Button {
                        var updated = browseState.currentRating
                        updated.favorite.toggle()
                        browseState.currentRating = updated
                        browseState.updateCurrentRating(
                            RatingUpdateBody(favorite: updated.favorite)
                        )
                    } label: {
                        Image(systemName: browseState.currentRating.favorite ? "star.fill" : "star")
                            .foregroundColor(browseState.currentRating.favorite ? .yellow : .white)
                    }
                }

                Button { showDetails = true } label: {
                    Image(systemName: "ellipsis")
                        .foregroundColor(.white)
                }
            }
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 12)
    }

    // MARK: - Image area

    @State private var showFaces = false
    @Environment(\.readsOnly) private var readsOnly

    @ViewBuilder
    private var imageArea: some View {
        if let detail = browseState.assetDetail, detail.isVideo {
            LightboxVideoPlayerView(
                detail: detail,
                libraryRootPath: nil,
                client: client,
                start: browseState.videoStart
            )
        } else if let assetId = browseState.selectedAssetId {
            ZStack {
                AuthenticatedImageView(
                    assetId: assetId,
                    client: client,
                    type: .proxy
                )
                .aspectRatio(contentMode: .fit)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .clipped()

                if showFaces,
                   let detail = browseState.assetDetail,
                   let width = detail.width,
                   let height = detail.height {
                    iOSFaceOverlayView(
                        assetId: assetId,
                        imageWidth: width,
                        imageHeight: height,
                        client: client,
                        browseState: browseState
                    )
                }
            }
        } else {
            Color.clear
        }
    }

    // MARK: - Bottom bar

    @State private var shareItem: ShareableImage?
    @State private var isPreparingShare = false

    private var bottomBar: some View {
        HStack(spacing: 0) {
            bottomButton(
                "Share",
                systemImage: "square.and.arrow.up",
                isLoading: isPreparingShare
            ) {
                Task { await prepareShare() }
            }
            if browseState.canAddToProjects, collectionsState != nil {
                bottomButton("Add to", systemImage: "plus.rectangle.on.folder") {
                    addingAssetId = browseState.selectedAssetId.map(AddingAsset.init)
                }
                .accessibilityLabel("Add to a project")
            }
            let trash = browseState.trashButton
            if trash != .hidden {
                bottomButton("Trash", systemImage: "trash", isLoading: browseState.isTrashing) {
                    Task { await browseState.trashOpenClip() }
                }
                .disabled(trash == .waiting)
                .accessibilityLabel("Move to the trash")
            }
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 8)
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
        .sheet(item: $shareItem) { item in
            ShareSheet(items: [item.url])
                .ignoresSafeArea()
        }
    }

    /// Fetches the proxy bytes for the current asset, writes them to a
    /// temp file, then surfaces the file URL via the share sheet so the
    /// user can save to camera roll or send anywhere.
    private func prepareShare() async {
        guard let assetId = browseState.selectedAssetId, !isPreparingShare else { return }
        isPreparingShare = true
        defer { isPreparingShare = false }

        do {
            guard let data = try await client?.getData(ClipFile.preview.path(assetId)) else {
                return
            }
            // Build a sensible filename — strip the path, fall back to assetId.
            let filename: String
            if let detail = browseState.assetDetail {
                filename = (detail.relPath as NSString).lastPathComponent
            } else {
                filename = "\(assetId).jpg"
            }
            let url = FileManager.default.temporaryDirectory
                .appendingPathComponent(filename)
            try data.write(to: url, options: .atomic)
            shareItem = ShareableImage(url: url)
        } catch {
            // Swallow — the share button just doesn't open. Logging
            // here would be noise; users can retry.
        }
    }

    private func bottomButton(
        _ label: String,
        systemImage: String,
        isLoading: Bool = false,
        action: @escaping () -> Void
    ) -> some View {
        Button(action: action) {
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
            .frame(maxWidth: .infinity)
        }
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
                                        .background(Color.gray.opacity(0.2))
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

// MARK: - Share sheet plumbing

/// Identifiable wrapper around a temp-file URL so SwiftUI's `.sheet(item:)`
/// dismisses the share sheet when set back to nil.
private struct ShareableImage: Identifiable {
    let url: URL
    var id: String { url.path }
}

/// Wraps `UIActivityViewController` so SwiftUI can present it as a sheet.
private struct ShareSheet: UIViewControllerRepresentable {
    let items: [Any]

    func makeUIViewController(context: Context) -> UIActivityViewController {
        UIActivityViewController(activityItems: items, applicationActivities: nil)
    }

    func updateUIViewController(_ controller: UIActivityViewController, context: Context) {}
}
