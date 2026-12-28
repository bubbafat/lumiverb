import SwiftUI

/// Cluster review panel — vertical list of unnamed face clusters with a
/// "name this person" inline form. Phase 6 M5 of ADR-014.
///
/// Each card surfaces the cluster's representative face crops, the top
/// few similar people (so frequent subjects are one click to merge),
/// and a free-form text field for naming a brand-new person. Dismissing
/// a cluster shows Undo for 5 seconds in a bar under the cards.
public struct ClusterReviewView: View {
    @ObservedObject public var state: ClusterReviewState
    @ObservedObject public var browseState: BrowseState
    public let client: APIClient?

    public init(state: ClusterReviewState, browseState: BrowseState, client: APIClient?) {
        self.state = state
        self.browseState = browseState
        self.client = client
    }

    /// The cluster whose name box is being typed in.
    @State private var naming: String?

    public var body: some View {
        VStack(spacing: 0) {
            ScrollViewReader { reader in
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    header

                    if state.truncated {
                        truncatedBanner
                    }

                    if state.pending {
                        Text("Updating")
                            .font(.caption)
                            .foregroundColor(.secondary)
                    }

                    if let error = state.error, !(state.didNotLoad && state.clusters.isEmpty) {
                        errorBanner(error)
                    }

                    if state.clusters.isEmpty && !state.isLoading {
                        if state.didNotLoad, let error = state.error {
                            DidNotLoad(error) { await state.loadClusters() }
                                .padding(.top, 80)
                        } else {
                            emptyState
                        }
                    } else {
                        ForEach(state.clusters) { cluster in
                            ClusterCardView(
                                cluster: cluster,
                                state: state,
                                browseState: browseState,
                                client: client,
                                naming: $naming
                            )
                            .id(cluster.clusterId)
                            .transition(.opacity.combined(with: .move(edge: .leading)))
                            .onAppear {
                                Task {
                                    await state.loadNearestPeople(forCluster: cluster.clusterId)
                                }
                            }
                        }
                    }

                    if state.isLoading {
                        ProgressView()
                            .padding()
                            .frame(maxWidth: .infinity)
                    }
                }
                .padding(20)
                .animation(.easeInOut(duration: 0.2), value: state.clusters.count)
            }
            #if os(iOS)
            // The people named like what's typed are listed under the name box, where the keyboard would
            // cover them on any card but the top one: the card being named goes to the top. Room under the
            // last card meanwhile, so it can go there too.
            .contentMargins(.bottom, naming == nil ? 0 : 360, for: .scrollContent)
            .onChange(of: naming) { _, id in
                guard let id else { return }
                Task {
                    // After the system's own scroll, which only brings the field into sight.
                    try? await Task.sleep(for: .milliseconds(350))
                    withAnimation(.easeInOut(duration: 0.25)) { reader.scrollTo(id, anchor: .top) }
                }
            }
            .onChange(of: state.clusters.count) {
                if let id = naming, !state.clusters.contains(where: { $0.clusterId == id }) { naming = nil }
            }
            #endif
            }

            if state.lastDismissedPersonId != nil {
                // Under the cards, never over one: a card there couldn't be used until it went.
                undoBar
                    .transition(.move(edge: .bottom).combined(with: .opacity))
            }
        }
        .animation(.easeInOut(duration: 0.2), value: state.lastDismissedPersonId)
        .onAppear {
            // Use unstructured Task so a transient view teardown doesn't
            // surface as a `cancelled` error (same lesson as PeopleView).
            Task { await state.loadIfNeeded() }
        }
    }

    // MARK: - Sections

    private var header: some View {
        HStack(alignment: .firstTextBaseline) {
            Text("Review Faces")
                .font(.largeTitle)
                .fontWeight(.bold)
            Spacer()
            if !state.clusters.isEmpty {
                Text("\(state.clusters.count) group\(state.clusters.count == 1 ? "" : "s")")
                    .font(.callout)
                    .foregroundColor(.secondary)
            }
            Button {
                Task { await state.loadClusters() }
            } label: {
                Label("Refresh", systemImage: "arrow.clockwise")
            }
            .controlSize(.small)
            .disabled(state.isLoading)
        }
    }

    private var truncatedBanner: some View {
        HStack(spacing: 8) {
            Image(systemName: "exclamationmark.triangle.fill")
                .foregroundColor(.yellow)
            Text("Showing the biggest groups. Name some to see more.")
                .font(.callout)
            Spacer()
        }
        .padding(10)
        .background(Color.yellow.opacity(0.15))
        .cornerRadius(8)
    }

    private func errorBanner(_ message: String) -> some View {
        HStack(spacing: 8) {
            Image(systemName: "exclamationmark.octagon.fill")
                .foregroundColor(.red)
            Text(message)
                .font(.callout)
                .lineLimit(2)
                .copiesWhenHeld(message)
            Spacer()
            Button("Dismiss") { state.error = nil }
                .controlSize(.small)
        }
        .padding(10)
        .background(Color.red.opacity(0.12))
        .cornerRadius(8)
    }

    private var emptyState: some View {
        VStack(spacing: 12) {
            Image(systemName: "checkmark.seal.fill")
                .font(.system(size: 40))
                .foregroundColor(.green)
            Text("All groups reviewed")
                .font(.title3)
            Text("Run face detection on new photos to find more people to name.")
                .font(.caption)
                .foregroundColor(.secondary)
        }
        .frame(maxWidth: .infinity)
        .padding(.top, 80)
    }

    private var undoBar: some View {
        HStack(spacing: 12) {
            Text("Group dismissed")
            Spacer()
            Button("Undo") {
                Task { await state.undoLastDismiss() }
            }
            .fontWeight(.semibold)
        }
        .padding(.horizontal, 20)
        .padding(.vertical, 12)
        .background(.bar)
        .overlay(alignment: .top) { Divider() }
    }
}

// MARK: - Cluster card

/// One cluster card: face-crop strip on the left, name field + suggested
/// people + dismiss on the right. The face crops are pulled from
/// `/v1/faces/{face_id}/crop` via the existing `FaceThumbnailView`
/// (which already handles the auth + caching path).
struct ClusterCardView: View {
    let cluster: ClusterItem
    @ObservedObject var state: ClusterReviewState
    @ObservedObject var browseState: BrowseState
    let client: APIClient?
    /// The cluster being named, for the list to bring its card to the top (iOS).
    @Binding var naming: String?

    @State private var nameInput: String = ""
    @FocusState private var typing: Bool
    /// Showing all its faces, in rows, instead of the first few in one.
    @State private var opened = false
    /// Refresh lets go of what was loaded, so the card folds.
    private var expanded: Bool { opened && state.faces(of: cluster).count > cluster.faces.count }

    private var isPending: Bool {
        state.pendingMutations.contains(cluster.clusterId)
    }

    private var suggestions: [NearestPersonItem] {
        state.nearestPeople[cluster.clusterId] ?? []
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            #if os(iOS)
            // iPhone screens are too narrow for facesStrip + actionsColumn
            // side by side. Stack vertically and let the strip scroll
            // horizontally within its own row.
            facesStrip
            if cluster.editable > 0 { actionsColumn }
            #else
            HStack(alignment: .top, spacing: 16) {
                facesStrip
                if cluster.editable > 0 { actionsColumn }
            }
            #endif
            if cluster.editable > 0 && !suggestions.isEmpty {
                Divider()
                suggestionsRow
            }
        }
        .padding(14)
        #if canImport(AppKit)
        .background(Color(nsColor: .controlBackgroundColor))
        #elseif canImport(UIKit)
        .background(Color(uiColor: .secondarySystemBackground))
        #endif
        .cornerRadius(10)
        .overlay(
            RoundedRectangle(cornerRadius: 10)
                .stroke(Color.secondary.opacity(0.2), lineWidth: 1)
        )
        .opacity(isPending ? 0.5 : 1.0)
        .disabled(isPending)
    }

    // MARK: - Faces strip

    /// What tapping one face does. On iPhone and iPad it opens the photo,
    /// and the face is tagged there with a tap on it; the Mac opens its
    /// tagging popover on the face straight away.
    #if os(iOS)
    private static let faceHint = "· tap a face to see its photo"
    #else
    private static let faceHint = "· tap a face to tag individually"
    #endif

    private var facesStrip: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 6) {
                Text("\(cluster.size) face\(cluster.size == 1 ? "" : "s")")
                    .font(.caption)
                    .foregroundColor(.secondary)
                if cluster.editable > 0 {
                    Text(Self.faceHint)
                        .font(.caption2)
                        .foregroundColor(.secondary.opacity(0.7))
                }
                if expanded {
                    Spacer(minLength: 0)
                    Button("Show fewer") { opened = false }
                        .font(.caption)
                        .buttonStyle(.borderless)
                }
            }

            if expanded { allFaces } else { firstFaces }
        }
    }

    /// Every face loaded so far, wrapped into rows, and a way to the rest.
    private var allFaces: some View {
        LazyVGrid(columns: [GridItem(.adaptive(minimum: 56, maximum: 80), spacing: 6)], alignment: .leading, spacing: 6) {
            ForEach(state.faces(of: cluster)) { face in
                faceButton(face)
            }
            if hidden > 0 { moreButton }
        }
    }

    private var firstFaces: some View {
        Group {
            #if os(iOS)
            // Horizontal scroll keeps the strip from overflowing the
            // card on narrow iPhone screens. macOS has plenty of width
            // and doesn't need the scroll wrapper.
            ScrollView(.horizontal, showsIndicators: false) {
                facesRow
            }
            #else
            facesRow
            #endif
        }
    }

    private var facesRow: some View {
        HStack(spacing: 6) {
            ForEach(cluster.faces.prefix(8)) { face in
                faceButton(face).frame(width: 64, height: 64)
            }
            if hidden > 0 {
                moreButton.frame(width: 64, height: 64)
            }
        }
    }

    private func faceButton(_ face: PersonFaceItem) -> some View {
        let moment = face.isVideo ? face.frameMs.map(FaceMoments.clock) : nil
        let from = face.isVideo ? "video" : "photo"
        let spoken = moment.map { "Face in a video, at \($0)" } ?? "Face in a \(from)"
        let help = moment.map { "Open this video at \($0) to tag just this face" }
            ?? "Open this \(from) to tag just this face"
        return Button {
            openLightbox(for: face)
        } label: {
            Color.gray.opacity(0.1)
                .aspectRatio(1, contentMode: .fit)
                .overlay { FaceThumbnailView(faceId: face.faceId, client: client) }
                .clipShape(RoundedRectangle(cornerRadius: 4))
                .overlay(alignment: .bottomTrailing) {
                    // From a video. Small, and no bigger with larger text: the
                    // face is what's to be seen here.
                    if face.isVideo {
                        Image(systemName: "play.fill")
                            .font(.system(size: 7))
                            .foregroundColor(.white)
                            .frame(width: 14, height: 14)
                            .background(Circle().fill(Color.black.opacity(0.55)))
                            .padding(3)
                    }
                }
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(spoken)
        .help(help)
    }

    /// How many of its faces the card isn't showing.
    private var hidden: Int {
        let loaded = state.faces(of: cluster).count
        return loaded - (expanded ? loaded : cluster.faces.count) + state.facesLeft(of: cluster)
    }

    /// "+23": shows the faces that aren't on the card yet.
    private var moreButton: some View {
        Button {
            Task {
                if expanded || state.faces(of: cluster).count == cluster.faces.count {
                    await state.loadMoreFaces(of: cluster)
                }
                opened = true
            }
        } label: {
            Color.gray.opacity(0.1)
                .aspectRatio(1, contentMode: .fit)
                .overlay {
                    if state.loadingFaces.contains(cluster.clusterId) {
                        ProgressView().controlSize(.small)
                    } else {
                        Text("+\(hidden)").font(.callout).foregroundColor(.accentColor)
                            .lineLimit(1).minimumScaleFactor(0.5).padding(2)
                    }
                }
                .clipShape(RoundedRectangle(cornerRadius: 4))
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel("Show \(hidden) more faces")
        .help("Show the other faces in this group")
    }

    /// Open the existing lightbox on the face's owning asset, with the
    /// face overlay forced on and this exact face marked. The Mac opens
    /// its assign popover on it too; on iPhone and iPad the sheet waits
    /// for a tap on a face. Gives the user a per-face escape hatch out of
    /// "name the whole cluster" — useful when HDBSCAN merged multiple
    /// real identities into one cluster.
    private func openLightbox(for face: PersonFaceItem) {
        // Install the cluster's full asset list as the lightbox prev/next
        // override so left/right arrows iterate the cluster's faces.
        // Install the parallel face_id list too — `BrowseState.navigateLightbox`
        // chains the highlight face from this list as the user steps
        // forward, so each cluster asset opens with its specific face
        // highlighted.
        let faces = expanded ? state.faces(of: cluster) : cluster.faces
        browseState.displayedAssetIdsOverride = faces.map(\.assetId)
        browseState.displayedFaceIdsOverride = faces.map(\.faceId)
        browseState.pendingHighlightFaceId = face.faceId
        // A video opens at the moment the face is from.
        let start = face.isVideo ? face.frameMs.map { Double($0) / 1000 } : nil
        Task { await browseState.openClip(assetId: face.assetId, startSeconds: start) }
    }

    // MARK: - Actions column (name input + dismiss)

    private var actionsColumn: some View {
        VStack(alignment: .leading, spacing: 8) {
            #if os(iOS)
            // iOS: text field on its own row, then Tag + Dismiss share
            // the action row to save vertical space.
            HStack(spacing: 6) {
                Image(systemName: "person.crop.circle.badge.plus")
                    .foregroundColor(.secondary)
                TextField("Name \(cluster.editableCount) faces…", text: $nameInput)
                    .textFieldStyle(.roundedBorder)
                    .submitLabel(.done)
                    .onSubmit(submitName)
                    .focused($typing)
                    .onChange(of: typing) { _, on in
                        if on { naming = cluster.clusterId } else if naming == cluster.clusterId { naming = nil }
                    }
            }
            namedLike
            HStack(spacing: 8) {
                Button("Tag \(cluster.editableCount)", action: submitName)
                    .buttonStyle(.borderedProminent)
                    .frame(maxWidth: .infinity)
                    .disabled(nameInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                if isPending {
                    ProgressView().controlSize(.small)
                }
                Button(role: .destructive) {
                    Task { await state.dismissCluster(cluster.clusterId) }
                } label: {
                    Label(cluster.editable == cluster.size ? "Dismiss" : "Dismiss \(cluster.editableCount)", systemImage: "trash")
                        .labelStyle(.iconOnly)
                }
                .buttonStyle(.bordered)
            }
            #else
            HStack(spacing: 6) {
                Image(systemName: "person.crop.circle.badge.plus")
                    .foregroundColor(.secondary)
                TextField("Name \(cluster.editableCount) faces…", text: $nameInput)
                    .textFieldStyle(.roundedBorder)
                    .onSubmit(submitName)
                Button("Tag \(cluster.editableCount)", action: submitName)
                    .keyboardShortcut(.return, modifiers: [])
                    .disabled(nameInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    .help("Tag every face in this cluster as one person — for heterogeneous clusters use the per-face thumbnails on the left")
            }
            namedLike
            HStack {
                Spacer()
                if isPending {
                    ProgressView().controlSize(.small)
                }
                Button(role: .destructive) {
                    Task { await state.dismissCluster(cluster.clusterId) }
                } label: {
                    Label(cluster.editable == cluster.size ? "Dismiss" : "Dismiss \(cluster.editableCount)", systemImage: "trash")
                }
                .controlSize(.small)
            }
            #endif
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    /// The people already named like what's in the name box, to pick from.
    private var namedLike: some View {
        NamedLikeList(typed: nameInput, client: client ?? state.client) { person in
            Task { await state.mergeCluster(cluster.clusterId, intoPersonId: person.personId) }
        }
    }

    // MARK: - Suggestions row

    private var suggestionsRow: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("Looks like…")
                .font(.caption)
                .foregroundColor(.secondary)
            #if os(iOS)
            // iOS: stack vertically so long names don't overflow.
            VStack(alignment: .leading, spacing: 6) {
                ForEach(suggestions) { person in
                    suggestionButton(person: person)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
            #else
            // macOS: horizontal scroll keeps the card compact since
            // window width is plentiful.
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) {
                    ForEach(suggestions) { person in
                        suggestionButton(person: person)
                    }
                }
            }
            #endif
        }
    }

    private func suggestionButton(person: NearestPersonItem) -> some View {
        Button {
            Task {
                await state.mergeCluster(
                    cluster.clusterId,
                    intoPersonId: person.personId
                )
            }
        } label: {
            HStack(spacing: 6) {
                Image(systemName: "person.crop.circle")
                    .foregroundColor(.secondary)
                VStack(alignment: .leading, spacing: 1) {
                    Text(person.displayName)
                        .font(.callout)
                        .lineLimit(1)
                    Text("\(person.faceCount) photos")
                        .font(.caption2)
                        .foregroundColor(.secondary)
                }
                Spacer(minLength: 0)
            }
            .padding(.horizontal, 8)
            .padding(.vertical, 4)
            .background(Color.accentColor.opacity(0.12))
            .cornerRadius(6)
        }
        .buttonStyle(.plain)
    }

    private func submitName() {
        let trimmed = nameInput.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        Task {
            await state.tagCluster(cluster.clusterId, as: trimmed)
        }
    }
}
