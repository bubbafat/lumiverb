import SwiftUI

/// Observable state for the cluster review panel (Phase 6 M5 of ADR-014).
///
/// Powers the "name this person" flow over the bounded
/// `GET /v1/faces/clusters` summary endpoint. Each cluster card has its
/// own lazy nearest-people fetch (cached here so revisiting doesn't
/// re-hit the server) and its own optimistic removal on a successful
/// name / dismiss. Clusters are named by `clusterId` (their faces), so a
/// card keeps naming the same faces however the list is reloaded; one that
/// changed since answers 409 cluster_changed, to whatever is done with it:
/// the list is then loaded again and says so (`groupChanged`), since a card
/// for faces that aren't grouped that way any more can do nothing.
@MainActor
public final class ClusterReviewState: ObservableObject {

    // MARK: - Cluster list

    /// The groups (`Loaded`): nil until the list is here.
    @Published public private(set) var groups = Loaded<TheList, [ClusterItem]>()
    /// The groups listed. Set to change what's listed: one named or
    /// dismissed here.
    public var clusters: [ClusterItem] {
        get { groups.items }
        set { groups.change(for: .whole) { $0 = newValue } }
    }
    @Published public var truncated: Bool = false
    @Published public var maxClusterSize: Int = 0
    /// Faces changed since the clusters were computed; upkeep regroups them.
    @Published public var pending: Bool = false
    @Published public var isLoading: Bool = false
    @Published public var error: String?
    /// `error` is about the list itself, not about something done in it.
    public var didNotLoad: Bool { groups.problem != nil }
    /// How many times the groups have been loaded. Each load lets go of who a group looks like,
    /// so the cards ask again when this goes up.
    @Published public private(set) var loads = 0

    // MARK: - Per-cluster suggestion cache

    /// Lazily-fetched nearest-people suggestions, keyed by `clusterId`.
    /// Cleared whenever `loadClusters()` runs, since named people change them.
    @Published public var nearestPeople: [String: [NearestPersonItem]] = [:]
    private var inFlightNearest: Set<String> = []

    // MARK: - The rest of a cluster's faces

    /// Faces past the sample a card starts with, keyed by `clusterId`:
    /// loaded by its "+N". Cleared with the suggestions.
    @Published public private(set) var moreFaces: [String: [PersonFaceItem]] = [:]
    @Published public private(set) var loadingFaces: Set<String> = []
    /// Where each cluster's next page starts; its last page leaves `.end`.
    private var nextFaces: [String: NextFaces] = [:]
    private enum NextFaces { case after(String), end }

    // MARK: - Per-cluster mutation state

    /// Clusters currently being named/dismissed. Drives spinners
    /// and disables further actions on those cards.
    @Published public var pendingMutations: Set<String> = []

    /// Last dismiss result, for the undo toast. The server returns the
    /// dismissed-person id; deleting that person undoes the dismissal
    /// (Phase 6 M5 toast window — auto-clears after 5s).
    @Published public var lastDismissedPersonId: String?
    @Published public var lastDismissedClusterId: String?
    private var undoExpiryTask: Task<Void, Never>?

    public init(client: APIClient?) {
        self.client = client
    }

    static let changed = "That group has changed. Here are the groups as they are now."

    public let client: APIClient?

    // MARK: - Loading

    func loadIfNeeded() async {
        if clusters.isEmpty, error == nil {
            await loadClusters()
        }
    }

    /// Fetch the clusters as upkeep last computed them (reading never
    /// recomputes; `pending` says faces changed since).
    func loadClusters() async {
        guard let client else { return }

        isLoading = true
        error = nil
        // The groups on screen stay until the new list is here.
        groups.ask(.whole)
        defer { isLoading = false }

        nearestPeople = [:]
        moreFaces = [:]
        nextFaces = [:]

        do {
            let response: ClustersResponse = try await client.get(
                "/v1/faces/clusters",
                query: [
                    "limit": "50",
                    "faces_per_cluster": "8",
                    "min_cluster_size": "3",
                ]
            )
            groups.answer(response.clusters, for: .whole)
            truncated = response.truncated
            maxClusterSize = response.maxClusterSize
            pending = response.pending
            loads += 1
        } catch {
            if APIError.isCancellation(error) { return }
            let said = "Couldn't load the groups. \(APIError.said(error))"
            self.error = said
            groups.fail(said, for: .whole)
        }
    }

    // MARK: - All of a cluster's faces

    /// The faces loaded so far: the sample first, as the card showed it.
    func faces(of cluster: ClusterItem) -> [PersonFaceItem] {
        cluster.faces + (moreFaces[cluster.clusterId] ?? [])
    }

    /// How many of its faces aren't loaded yet; 0 once the server has no more.
    func facesLeft(of cluster: ClusterItem) -> Int {
        if case .end = nextFaces[cluster.clusterId] { return 0 }
        return max(0, cluster.size - faces(of: cluster).count)
    }

    /// The next faces of a cluster, 100 at a time.
    func loadMoreFaces(of cluster: ClusterItem) async {
        let id = cluster.clusterId
        guard let client, facesLeft(of: cluster) > 0, loadingFaces.insert(id).inserted else { return }
        defer { loadingFaces.remove(id) }
        var query = ["limit": "100"]
        if case .after(let face) = nextFaces[id] { query["after"] = face }
        do {
            let page: ClusterFacesResponse = try await client.get("/v1/faces/clusters/\(id)/faces", query: query)
            let shown = Set(faces(of: cluster).map(\.faceId))
            moreFaces[id, default: []] += page.items.filter { !shown.contains($0.faceId) }
            nextFaces[id] = page.nextCursor.map(NextFaces.after) ?? .end
        } catch {
            if APIError.isCancellation(error) { return }
            if Self.saysChanged(error) {
                await groupChanged()
            } else {
                self.error = "Couldn't show the other faces: \(APIError.said(error))"
            }
        }
    }

    // MARK: - Nearest people (suggestions)

    /// Lazy fetch of suggested people for `clusterId`. Idempotent —
    /// safe to call from `onAppear` on every card; the in-flight set
    /// prevents duplicate parallel fetches for the same cluster.
    func loadNearestPeople(forCluster clusterId: String) async {
        guard let client else { return }
        if nearestPeople[clusterId] != nil { return }
        if inFlightNearest.contains(clusterId) { return }
        inFlightNearest.insert(clusterId)
        defer { inFlightNearest.remove(clusterId) }

        do {
            let people: [NearestPersonItem] = try await client.get(
                "/v1/faces/clusters/\(clusterId)/nearest-people",
                query: ["limit": "5"]
            )
            nearestPeople[clusterId] = people
        } catch {
            // Non-fatal — empty suggestion list is the fallback.
            if !APIError.isCancellation(error) {
                nearestPeople[clusterId] = []
            }
        }
    }

    // MARK: - Mutations

    /// Create a new person from this whole cluster, then optimistically
    /// drop the card from the visible list.
    func nameCluster(_ clusterId: String, newPersonName name: String) async {
        let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        await mutate(clusterId) { client in
            let _: PersonItem = try await client.post(
                "/v1/faces/clusters/\(clusterId)/name",
                body: ClusterNameRequest(newPersonName: trimmed)
            )
        }
    }

    /// Name this whole cluster what was typed: the person who has that name
    /// already when someone does (`PersonItem.whoIs`), a new person otherwise.
    /// A second person of a name someone has was never what typing it meant.
    func tagCluster(_ clusterId: String, as typed: String) async {
        let trimmed = typed.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, client != nil else { return }
        pendingMutations.insert(clusterId)  // the card waits while it's looked up, too
        let existing = await PersonItem.whoIs(trimmed, client: client)
        if let existing {
            await mergeCluster(clusterId, intoPersonId: existing.personId)
        } else {
            await nameCluster(clusterId, newPersonName: trimmed)
        }
    }

    /// Merge this whole cluster into an existing person.
    func mergeCluster(_ clusterId: String, intoPersonId personId: String) async {
        await mutate(clusterId) { client in
            let _: PersonItem = try await client.post(
                "/v1/faces/clusters/\(clusterId)/name",
                body: ClusterNameRequest(existingPersonId: personId)
            )
        }
    }

    /// Dismiss the cluster as not-a-person (or noise). Captures the new
    /// dismissed-person id so the undo toast can DELETE it inside the
    /// 5-second window.
    func dismissCluster(_ clusterId: String) async {
        guard let client else { return }
        pendingMutations.insert(clusterId)
        defer { pendingMutations.remove(clusterId) }

        do {
            let result: ClusterDismissResult = try await client.post(
                "/v1/faces/clusters/\(clusterId)/dismiss"
            )
            removeCluster(clusterId)
            startUndoWindow(personId: result.personId, clusterId: clusterId)
        } catch {
            if APIError.isCancellation(error) { return }
            if Self.saysChanged(error) { return await groupChanged() }
            self.error = "Couldn't dismiss the group. \(APIError.said(error))"
        }
    }

    /// Undo the most recent dismissal by deleting the dismissed-person
    /// the server created. Only valid inside the 5-second window — after
    /// it expires the toast disappears and this is unreachable.
    func undoLastDismiss() async {
        guard let client, let personId = lastDismissedPersonId, let clusterId = lastDismissedClusterId else { return }
        cancelUndoWindow()
        do {
            try await client.delete("/v1/people/\(personId)")
            // Reload — the cluster shows again under its id (the server
            // hides only clusters with named or dismissed faces).
            await loadClusters()
        } catch {
            if APIError.isCancellation(error) { return }
            self.error = "Couldn't undo that. \(APIError.said(error))"
            startUndoWindow(personId: personId, clusterId: clusterId) // to try again
        }
    }

    private func startUndoWindow(personId: String, clusterId: String) {
        cancelUndoWindow()
        lastDismissedPersonId = personId
        lastDismissedClusterId = clusterId
        undoExpiryTask = Task { [weak self] in
            try? await Task.sleep(for: .seconds(5))
            guard !Task.isCancelled else { return }
            await MainActor.run {
                self?.lastDismissedPersonId = nil
                self?.lastDismissedClusterId = nil
            }
        }
    }

    private func cancelUndoWindow() {
        undoExpiryTask?.cancel()
        undoExpiryTask = nil
        lastDismissedPersonId = nil
        lastDismissedClusterId = nil
    }

    // MARK: - Helpers

    /// Run a name/merge mutation, then optimistically drop the card.
    /// Errors land on `self.error`, which the page keeps in sight.
    private func mutate(
        _ clusterId: String,
        op: (APIClient) async throws -> Void
    ) async {
        guard let client else { return }
        pendingMutations.insert(clusterId)
        defer { pendingMutations.remove(clusterId) }
        do {
            try await op(client)
            removeCluster(clusterId)
        } catch {
            if APIError.isCancellation(error) { return }
            if Self.saysChanged(error) { return await groupChanged() }
            self.error = "Couldn't save the name. \(APIError.said(error))"
        }
    }

    /// 409: the server has no group of these very faces any more (one of them was named or
    /// dismissed, or they were grouped again). The only 409 these requests are answered with.
    private static func saysChanged(_ error: Error) -> Bool {
        if case APIError.serverError(statusCode: 409, _) = error { return true }
        return false
    }

    /// Show the groups there are, and say why the list changed under the person's hands. Before
    /// this a name given to a changed group was refused in a banner at the top of the list, out
    /// of sight from the card, and the card stayed: every further try was refused the same way.
    private func groupChanged() async {
        await loadClusters()
        error = error ?? Self.changed  // the reload's own failure says more
    }

    private func removeCluster(_ clusterId: String) {
        clusters.removeAll { $0.clusterId == clusterId }
        nearestPeople.removeValue(forKey: clusterId)
        moreFaces.removeValue(forKey: clusterId)
        nextFaces.removeValue(forKey: clusterId)
    }
}
