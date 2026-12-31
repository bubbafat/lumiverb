import SwiftUI

/// Cluster review panel — vertical list of unnamed face clusters with a
/// "name this person" inline form. Phase 6 M5 of ADR-014.
///
/// Each card surfaces the cluster's representative face crops, the top
/// few similar people (so frequent subjects are one click to merge),
/// and a name box. On iPhone and iPad the box lists who is named like
/// what's typed, then `New person "…"`: a tap on a row names the faces,
/// and nothing else does. Dismissing a cluster shows Undo for 5 seconds
/// in a bar under the cards. What went wrong is said over the foot of the
/// list, where it stays in sight however far down the cards are scrolled.
public struct ClusterReviewView: View {
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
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
    /// How tall the message over the foot of the list is drawn.
    @State private var messageHeight: CGFloat = 0

    /// What went wrong, to say over the foot of the list. Not when the list itself didn't load
    /// and is empty: the page says that in the list's place.
    private var message: String? {
        state.didNotLoad && state.clusters.isEmpty ? nil : state.error
    }

    /// Room under the last card. For the message, so the card it lies over can be scrolled out
    /// from under it. On iPhone and iPad while a name is typed, for more: the people named like
    /// what's typed are listed under the name box, where the keyboard would cover them on any
    /// card but the top one, so the card being named goes to the top, the last card too.
    private var roomUnderCards: CGFloat {
        #if os(iOS)
        if naming != nil { return 360 }
        #endif
        return message == nil ? 0 : messageHeight
    }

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

                    WhenLoaded(state.groups, again: { await state.loadClusters() }) {
                        emptyState
                    } content: { _ in
                        ForEach(state.clusters) { cluster in
                            ClusterCardView(
                                cluster: cluster,
                                state: state,
                                browseState: browseState,
                                client: client,
                                naming: $naming
                            )
                            .id(cluster.clusterId)
                            .transition(Theme.Motion.slide(from: .leading, reduceMotion: reduceMotion))
                            .onAppear {
                                Task {
                                    await state.loadNearestPeople(forCluster: cluster.clusterId)
                                }
                            }
                            // And each time the groups are loaded again, which lets go of who
                            // each looked like: a card still on screen doesn't appear again.
                            .onChange(of: state.loads) {
                                Task {
                                    await state.loadNearestPeople(forCluster: cluster.clusterId)
                                }
                            }
                        }
                    }

                    // Listed again, with the groups still on screen.
                    if state.isLoading && state.groups.value != nil {
                        ProgressView()
                            .padding()
                            .frame(maxWidth: .infinity)
                    }
                }
                .padding(20)
                .animation(Theme.Motion.standard, value: state.clusters.count)
            }
            .contentMargins(.bottom, roomUnderCards, for: .scrollContent)
            .overlay(alignment: .bottom) {
                // What went wrong, over the foot of the list and over the keyboard. As a row of
                // the list it was at the top, out of sight of anyone who had scrolled down to the
                // card it was about. Drawn over the list and neither under it nor as an inset of
                // it: both change what the list takes for its height, and the card being named
                // then went about that much too high, its name box part under the Back button.
                if let message {
                    errorBanner(message)
                        .padding(.horizontal, 20)
                        .padding(.vertical, 8)
                        .background(.bar)
                        .overlay(alignment: .top) { Divider() }
                        .onGeometryChange(for: CGFloat.self) { $0.size.height } action: { messageHeight = $0 }
                        .transition(Theme.Motion.slide(from: .bottom, reduceMotion: reduceMotion))
                }
            }
            #if os(iOS)
            .onChange(of: naming) { _, id in
                guard let id else { return }
                Task {
                    // After the system's own scroll, which only brings the field into sight.
                    try? await Task.sleep(for: .milliseconds(350))
                    withAnimation(Theme.Motion.standard) { reader.scrollTo(id, anchor: .top) }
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
                    .transition(Theme.Motion.slide(from: .bottom, reduceMotion: reduceMotion))
            }
        }
        .animation(Theme.Motion.standard, value: state.lastDismissedPersonId)
        .animation(Theme.Motion.standard, value: message)
        .onChange(of: message) { _, said in
            // Read out as well: it appears away from where VoiceOver is.
            if let said { AccessibilityNotification.Announcement(said).post() }
        }
        .onAppear {
            // Use unstructured Task so a transient view teardown doesn't
            // surface as a `cancelled` error (same lesson as PeopleView).
            Task { await state.loadIfNeeded() }
        }
    }

    // MARK: - Sections

    /// One row where it fits. At the largest text sizes it doesn't, and the
    /// title takes a row of its own instead of breaking in mid-word.
    private var header: some View {
        ViewThatFits(in: .horizontal) {
            HStack(alignment: .firstTextBaseline) {
                headerTitle
                Spacer()
                headerCount
                refreshButton
            }
            VStack(alignment: .leading, spacing: 8) {
                headerTitle
                ViewThatFits(in: .horizontal) {
                    HStack(alignment: .firstTextBaseline) {
                        headerCount
                        Spacer()
                        refreshButton
                    }
                    VStack(alignment: .leading, spacing: 8) {
                        headerCount
                        refreshButton
                    }
                }
            }
        }
    }

    private var headerTitle: some View {
        Text("Review Faces")
            .font(.largeTitle)
            .fontWeight(.bold)
    }

    @ViewBuilder
    private var headerCount: some View {
        if !state.clusters.isEmpty {
            Text("\(state.clusters.count) group\(state.clusters.count == 1 ? "" : "s")")
                .font(.callout)
                .foregroundColor(.secondary)
        }
    }

    private var refreshButton: some View {
        Button {
            Task { await state.loadClusters() }
        } label: {
            Label("Refresh", systemImage: "arrow.clockwise")
                .finger()
        }
        .controlSize(.small)
        .disabled(state.isLoading)
    }

    private var truncatedBanner: some View {
        HStack(spacing: 8) {
            Image(systemName: "info.circle.fill")
                .foregroundColor(Theme.accent)
                .accessibilityHidden(true)
            Text("Showing the biggest groups. Name some to see more.")
                .font(.callout)
            Spacer()
        }
        .padding(10)
        .background(Theme.accent.opacity(0.12))
        .cornerRadius(Theme.Corner.small)
    }

    private func errorBanner(_ message: String) -> some View {
        HStack(spacing: 8) {
            Image(systemName: "exclamationmark.triangle.fill")
                .foregroundColor(Theme.error)
                .accessibilityHidden(true)
            Text(message)
                .font(.callout)
                .lineLimit(2)
                .copiesWhenHeld(message)
            Spacer()
            Button("Dismiss") { state.error = nil }
                .controlSize(.small)
        }
        .padding(10)
        .background(Theme.error.opacity(0.12))
        .cornerRadius(Theme.Corner.small)
    }

    private var emptyState: some View {
        VStack(spacing: 12) {
            Image(systemName: "checkmark.seal.fill")
                .font(.system(size: 40))
                .foregroundColor(Theme.success)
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
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 6) {
                    faceCount
                    faceHintText
                    if expanded {
                        Spacer(minLength: 0)
                        showFewer
                    }
                }
                VStack(alignment: .leading, spacing: 2) {
                    faceCount
                    faceHintText
                    if expanded { showFewer }
                }
            }

            if expanded { allFaces } else { firstFaces }
        }
    }

    private var faceCount: some View {
        Text("\(cluster.size) face\(cluster.size == 1 ? "" : "s")")
            .font(.caption)
            .foregroundColor(.secondary)
    }

    @ViewBuilder
    private var faceHintText: some View {
        if cluster.editable > 0 {
            Text(Self.faceHint)
                .font(.caption2)
                .foregroundColor(.secondary)
        }
    }

    private var showFewer: some View {
        Button("Show fewer") { opened = false }
            .font(.caption)
            .buttonStyle(.borderless)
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
            Theme.placeholder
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
            Theme.placeholder
                .aspectRatio(1, contentMode: .fit)
                .overlay {
                    if state.loadingFaces.contains(cluster.clusterId) {
                        ProgressView().controlSize(.small)
                    } else {
                        Text("+\(hidden)").font(.callout).foregroundColor(Theme.accent)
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
            // iOS: the name box and Dismiss on one row, and under them what the box offers
            // (`namedLike`). A tap on one of those rows is the only thing that names the faces.
            // There was a "Tag all 25" button too, which took whatever was in the box: with part
            // of a name typed and its owner listed just above, it made a new person of the part.
            // The keyboard's Done did the same; it only closes the keyboard now.
            HStack(spacing: 8) {
                Image(systemName: "person.crop.circle.badge.plus")
                    .foregroundColor(.secondary)
                TextField("Name \(cluster.editableCount) faces…", text: $nameInput)
                    .textFieldStyle(.roundedBorder)
                    .submitLabel(.done)
                    .focused($typing)
                    .onChange(of: typing) { _, on in
                        if on { naming = cluster.clusterId } else if naming == cluster.clusterId { naming = nil }
                    }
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
            namedLike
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

    /// The people already named like what's in the name box, to pick from, and on iPhone and
    /// iPad a last row that makes a new person of it.
    private var namedLike: some View {
        NamedLikeList(typed: nameInput, client: client ?? state.client, new: newPerson) { person in
            Task { await state.mergeCluster(cluster.clusterId, intoPersonId: person.personId) }
        }
    }

    /// What a tap on `New person "…"` does. It asks who has that name once more
    /// (`tagCluster`), so a name someone was given a moment ago still means them. nil on the
    /// Mac, which names with its Tag button and Return.
    private var newPerson: ((String) -> Void)? {
        #if os(iOS)
        return { name in Task { await state.tagCluster(cluster.clusterId, as: name) } }
        #else
        return nil
        #endif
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
                        .nameLines()
                    Text("\(person.faceCount) photos")
                        .font(.caption2)
                        .foregroundColor(.secondary)
                }
                Spacer(minLength: 0)
            }
            .padding(.horizontal, 8)
            .padding(.vertical, 4)
            .background(Theme.accent.opacity(0.12))
            .cornerRadius(6)
        }
        .buttonStyle(.plain)
    }

    #if !os(iOS)
    private func submitName() {
        let trimmed = nameInput.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        Task {
            await state.tagCluster(cluster.clusterId, as: trimmed)
        }
    }
    #endif
}
