import SwiftUI
import LumiverbKit

/// Face overlay for the iOS lightbox. Loads face boxes for the current
/// asset and renders them as tappable rectangles. Tapping opens an
/// assignment sheet that lets the user pick an existing person or
/// create a new one.
///
/// Layout: aspect-fit math identical to the macOS `FaceOverlayView`,
/// scaled to whatever frame the view is given. The view is meant to
/// be overlaid on top of the lightbox image with the same frame.
struct iOSFaceOverlayView: View {
    let assetId: String
    let imageWidth: Int
    let imageHeight: Int
    let client: APIClient?
    /// Carries the face Review Faces opened this photo for. That face is
    /// drawn with a thicker outline in `Theme.faceOpen`. The assignment sheet opens only when a
    /// face is tapped: opened by itself it covered the photo the person
    /// came to look at.
    @ObservedObject var browseState: BrowseState

    @StateObject private var vm = iOSFaceOverlayViewModel()
    @Environment(\.readsOnly) private var readsOnly

    var body: some View {
        GeometryReader { proxy in
            let imgRect = aspectFitRect(
                contentSize: CGSize(width: imageWidth, height: imageHeight),
                in: proxy.size
            )
            let boxes = drawn(in: imgRect)
            ZStack(alignment: .topLeading) {
                Color.clear.allowsHitTesting(false)

                ForEach(boxes, id: \.id) { shown in
                    if let face = vm.faces.first(where: { $0.faceId == shown.id }) {
                        // A small face answers taps around it too (FaceTap).
                        let area = FaceTap.area(of: shown.box)
                        faceBox(
                            face: face,
                            isHighlighted: face.faceId == vm.highlightedFaceId
                        )
                        .frame(width: shown.box.width, height: shown.box.height)
                        .frame(width: area.width, height: area.height)
                        .contentShape(Rectangle())
                        .onTapGesture(coordinateSpace: .named(Self.photo)) { point in
                            // Naming a face changes something: not in the demo.
                            guard !readsOnly else { return }
                            let meant = FaceTap.face(at: point, of: boxes) ?? face.faceId
                            vm.selectedFace = vm.faces.first { $0.faceId == meant }
                        }
                        .accessibilityElement()
                        .accessibilityLabel(face.person.flatMap { $0.dismissed ? nil : $0.displayName } ?? "Unnamed face")
                        // In the demo a face can't be named: it isn't a button there.
                        .accessibilityAddTraits(readsOnly ? [] : .isButton)
                        .position(x: area.midX, y: area.midY)
                    }
                }
            }
            .coordinateSpace(.named(Self.photo))
        }
        .task(id: assetId) {
            // Capture the cluster-review handoff first so we can clear it
            // out of browseState before any other listener consumes it.
            let pendingHighlight = browseState.pendingHighlightFaceId
            if pendingHighlight != nil {
                browseState.pendingHighlightFaceId = nil
            }
            await vm.loadFaces(client: client, assetId: assetId)
            // Mark the face Review Faces came for. The photo stays in
            // view: the sheet waits for a tap on a face.
            if let highlight = pendingHighlight,
               vm.faces.contains(where: { $0.faceId == highlight }) {
                vm.highlightedFaceId = highlight
            }
        }
        .sheet(item: $vm.selectedFace) { face in
            iOSFaceAssignmentSheet(
                face: face,
                client: client,
                onMutated: {
                    // Refetch from the server so the face list reflects
                    // the new assignment. Local patching would require
                    // a public FaceListItem init, and a refetch is one
                    // network call so it's fine.
                    Task {
                        await vm.loadFaces(client: client, assetId: assetId)
                        // Cluster review auto-advance: after tagging the
                        // highlighted face, jump to the next face in the
                        // cluster (if any). Mirrors the macOS auto-advance
                        // flow added in commit dceccab.
                        if face.faceId == vm.highlightedFaceId {
                            vm.highlightedFaceId = nil
                            try? await Task.sleep(for: .milliseconds(250))
                            await advanceToNextClusterFace()
                        }
                    }
                }
            )
        }
    }

    /// The name of the overlay's coordinates, for where a tap landed.
    private static let photo = "photo"

    /// Where each face is drawn, in the overlay's coordinates.
    private func drawn(in imgRect: CGRect) -> [(id: String, box: CGRect)] {
        vm.faces.compactMap { face in
            guard let bb = face.boundingBox else { return nil }
            return (face.faceId, CGRect(
                x: imgRect.minX + CGFloat(bb.x) * imgRect.width,
                y: imgRect.minY + CGFloat(bb.y) * imgRect.height,
                width: CGFloat(bb.width) * imgRect.width,
                height: CGFloat(bb.height) * imgRect.height
            ))
        }
    }

    /// Advance to the next asset in the cluster review override list.
    /// `BrowseState.navigateLightbox(direction: 1)` walks the override
    /// arrays and updates `pendingHighlightFaceId` for the next asset,
    /// which we'll consume on the next `.task(id:)` cycle when the
    /// lightbox swaps to the new asset.
    private func advanceToNextClusterFace() async {
        guard browseState.displayedAssetIdsOverride != nil else { return }
        browseState.navigateLightbox(direction: 1)
    }

    @ViewBuilder
    private func faceBox(face: FaceListItem, isHighlighted: Bool) -> some View {
        let identified = face.person != nil && face.person?.dismissed != true
        // Without a name: white with a dark edge, so it shows on snow and on a night sky.
        let borderColor: Color = isHighlighted ? Theme.faceOpen : (identified ? Theme.faceNamed : .white)
        let lineWidth: CGFloat = isHighlighted ? 3 : 2
        ZStack(alignment: .bottom) {
            Rectangle()
                .stroke(Color.black.opacity(0.45), lineWidth: lineWidth + 2)
            Rectangle()
                .stroke(borderColor, lineWidth: lineWidth)
            if let person = face.person, !person.dismissed {
                Text(person.displayName)
                    .font(.caption2.weight(.medium))
                    .lineLimit(1)
                    .padding(.horizontal, 6)
                    .padding(.vertical, 2)
                    .background(Theme.successFill)
                    .foregroundColor(Theme.onFill)
                    .clipShape(Capsule())
                    .offset(y: 14)
            }
        }
    }

    /// Compute the aspect-fit rect of `contentSize` inside `containerSize`.
    /// Mirrors the helper in the shared FaceOverlayView.
    private func aspectFitRect(contentSize: CGSize, in containerSize: CGSize) -> CGRect {
        let contentRatio = contentSize.width / contentSize.height
        let containerRatio = containerSize.width / containerSize.height
        var rect = CGRect.zero
        if contentRatio > containerRatio {
            rect.size.width = containerSize.width
            rect.size.height = containerSize.width / contentRatio
            rect.origin.x = 0
            rect.origin.y = (containerSize.height - rect.size.height) / 2
        } else {
            rect.size.height = containerSize.height
            rect.size.width = containerSize.height * contentRatio
            rect.origin.y = 0
            rect.origin.x = (containerSize.width - rect.size.width) / 2
        }
        return rect
    }
}

// MARK: - View model

@MainActor
final class iOSFaceOverlayViewModel: ObservableObject {
    /// The faces on this photo: none until its own are here.
    @Published private(set) var onPhoto = Loaded<String, [FaceListItem]>()
    var faces: [FaceListItem] { onPhoto.items }
    @Published var selectedFace: FaceListItem?
    @Published var highlightedFaceId: String?

    func loadFaces(client: APIClient?, assetId: String) async {
        guard let client else { return }
        onPhoto.ask(assetId)
        do {
            let response: FaceListResponse = try await client.get(
                "/v1/assets/\(assetId)/faces"
            )
            onPhoto.answer(response.faces, for: assetId)
        } catch {
            onPhoto.fail(APIError.said(error), for: assetId)
        }
    }

}

// MARK: - Assignment sheet

/// Sheet shown when the user taps a face. Lets them assign to an
/// existing person, create a new person, or remove an existing
/// assignment.
struct iOSFaceAssignmentSheet: View {
    let face: FaceListItem
    let client: APIClient?
    let onMutated: () -> Void

    @Environment(\.dismiss) private var dismiss

    @State private var nearestPeople: [NearestPersonItem] = []
    @State private var isLoadingNearest = false
    @State private var newPersonName: String = ""
    /// The people already named like what's in the name box.
    @State private var namedLike: [PersonItem] = []
    @FocusState private var typingName: Bool
    private static let nameRow = "name"
    @State private var isMutating = false
    @State private var error: String?

    var body: some View {
        NavigationStack {
            ScrollViewReader { reader in
            List {
                if let person = face.person, !person.dismissed {
                    Section("Currently Assigned") {
                        HStack {
                            Image(systemName: "person.crop.circle.fill")
                                .foregroundColor(Theme.success)
                            Text(person.displayName)
                            Spacer()
                            Button("Remove") {
                                Task { await unassign() }
                            }
                            .disabled(isMutating)
                        }
                    }
                }

                if !nearestPeople.isEmpty {
                    Section("Looks Like…") {
                        ForEach(nearestPeople) { person in
                            Button {
                                Task { await assign(toPersonId: person.personId, name: person.displayName) }
                            } label: {
                                HStack {
                                    Image(systemName: "person.crop.circle")
                                        .foregroundColor(Theme.accent)
                                    name(person.displayName)
                                    Spacer()
                                    Text("\(person.faceCount)")
                                        .font(.caption)
                                        .foregroundColor(.secondary)
                                }
                            }
                            .disabled(isMutating)
                        }
                    }
                } else if isLoadingNearest {
                    Section {
                        HStack {
                            ProgressView().controlSize(.small)
                            Text("Looking for matches…")
                                .foregroundColor(.secondary)
                        }
                    }
                }

                Section("New Person") {
                    HStack {
                        TextField("Name", text: $newPersonName)
                            .textInputAutocapitalization(.words)
                            .disableAutocorrection(true)
                            .focused($typingName)
                            .submitLabel(.done)
                            .onSubmit {
                                let name = newPersonName.trimmingCharacters(in: .whitespaces)
                                if !name.isEmpty && !isMutating { Task { await assign(newName: newPersonName) } }
                            }
                        Button("Add") {
                            Task { await assign(newName: newPersonName) }
                        }
                        .disabled(newPersonName.trimmingCharacters(in: .whitespaces).isEmpty || isMutating)
                    }
                    .id(Self.nameRow)
                    .task(id: newPersonName) {
                        if let found = await PersonItem.named(likeTyped: newPersonName, client: client) {
                            namedLike = found
                        }
                    }
                    // The people already named like what's typed, to pick instead of typing the rest
                    // (in a list each is a row of its own, so not NamedLikeList).
                    ForEach(namedLike) { person in
                        Button {
                            Task { await assign(toPersonId: person.personId, name: person.displayName) }
                        } label: {
                            HStack {
                                Image(systemName: "person.crop.circle.badge.checkmark")
                                    .foregroundColor(Theme.accent)
                                name(person.displayName)
                                Spacer()
                                Text("\(person.faceCount)")
                                    .font(.caption)
                                    .foregroundColor(.secondary)
                            }
                        }
                        .disabled(isMutating)
                    }
                }

                if let error {
                    Section {
                        ProblemLabel(error, font: .caption)
                    }
                }
            }
            // The people named like what's typed are rows under the name box, the last thing in the list, where
            // the keyboard would cover them: while a name is typed the box goes to the top, with room under it.
            .contentMargins(.bottom, typingName ? 360 : 0, for: .scrollContent)
            .onChange(of: typingName) { _, on in
                guard on else { return }
                Task {
                    // After the system's own scroll, which only brings the field into sight.
                    try? await Task.sleep(for: .milliseconds(350))
                    withAnimation(Theme.Motion.standard) { reader.scrollTo(Self.nameRow, anchor: .top) }
                }
            }
            }
            .navigationTitle("Tag Face")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Button("Cancel") { dismiss() }
                }
            }
            .task {
                await loadNearestPeople()
            }
        }
        .presentationDetents([.medium, .large])
        .solidSheet()
    }

    /// A person to pick, in the colour of ordinary text. As a button's label a name took the
    /// app's blue, the weakest of the text colours on a dark row (about 4 to 1, where ordinary
    /// text is about 14 to 1). The icon beside it stays blue, and says the row can be tapped.
    /// `Color.primary`, not the style `.primary`: inside a button that one is the tint again.
    private func name(_ name: String) -> some View {
        Text(name).foregroundStyle(Color.primary)
    }

    private func loadNearestPeople() async {
        guard let client else { return }
        isLoadingNearest = true
        defer { isLoadingNearest = false }
        do {
            // Server returns a bare list, not wrapped in an envelope.
            let people: [NearestPersonItem] = try await client.get(
                "/v1/faces/\(face.faceId)/nearest-people",
                query: ["limit": "5"]
            )
            // Filter out the currently-assigned person.
            let currentId = face.person?.personId
            nearestPeople = people.filter { $0.personId != currentId }
        } catch {
            nearestPeople = []
        }
    }

    private func assign(toPersonId personId: String, name: String) async {
        guard let client else { return }
        isMutating = true
        error = nil
        defer { isMutating = false }
        do {
            // If face already has a person, unassign first — the API
            // rejects silent reassignment.
            if face.person != nil {
                try await client.delete("/v1/faces/\(face.faceId)/assign")
            }
            let body = FaceAssignRequest(personId: personId)
            let _: FaceAssignResponse = try await client.post(
                "/v1/faces/\(face.faceId)/assign",
                body: body
            )
            onMutated()
            dismiss()
        } catch {
            self.error = "Couldn't name the face. \(APIError.said(error))"
        }
    }

    private func assign(newName: String) async {
        let trimmed = newName.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, let client else { return }
        // Someone has this name already: it means them, not a second person of the name.
        if let existing = await PersonItem.whoIs(trimmed, client: client) {
            await assign(toPersonId: existing.personId, name: existing.displayName)
            return
        }
        isMutating = true
        error = nil
        defer { isMutating = false }
        do {
            if face.person != nil {
                try await client.delete("/v1/faces/\(face.faceId)/assign")
            }
            let body = FaceAssignRequest(newPersonName: trimmed)
            let _: FaceAssignResponse = try await client.post(
                "/v1/faces/\(face.faceId)/assign",
                body: body
            )
            onMutated()
            dismiss()
        } catch {
            self.error = "Couldn't add the person. \(APIError.said(error))"
        }
    }

    private func unassign() async {
        guard let client else { return }
        isMutating = true
        error = nil
        defer { isMutating = false }
        do {
            try await client.delete("/v1/faces/\(face.faceId)/assign")
            onMutated()
            dismiss()
        } catch {
            self.error = "Couldn't take the name off. \(APIError.said(error))"
        }
    }
}
