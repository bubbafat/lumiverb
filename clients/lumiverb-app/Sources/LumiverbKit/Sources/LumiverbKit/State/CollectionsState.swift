import Foundation

enum CollectionsError: Error {
    case noClient
}

/// Observable state for the collections feature. Holds the list of
/// collections, the currently-open collection's assets, and loading flags.
@MainActor
public final class CollectionsState: ObservableObject {
    private let client: APIClient?
    private let auth: AuthManager?

    // MARK: - List

    @Published public var collections: [Project] = []
    @Published public var isLoadingList = false

    // MARK: - Detail

    @Published public var openCollection: Project?
    @Published public var collectionAssets: [ProjectAsset] = []
    @Published public var isLoadingAssets = false
    @Published public var nextCursor: String?
    /// Why the open project's clips didn't load, or not all of them.
    @Published public private(set) var assetsError: String?

    // MARK: - Mutations

    @Published public var error: String?

    /// `auth` keeps "don't ask again" when a password is asked for; without it, that isn't offered.
    public init(client: APIClient?, auth: AuthManager? = nil) {
        self.client = client
        self.auth = auth
    }

    // MARK: - List operations

    public func loadCollections() async {
        guard let client else { return }
        isLoadingList = true
        error = nil
        do {
            collections = try await client.listProjects()
        } catch {
            self.error = "Couldn't load your projects: \(APIError.said(error))"
        }
        isLoadingList = false
    }

    // MARK: - Detail operations

    public func openCollectionDetail(_ collection: Project) async {
        guard let client else { return }
        openCollection = collection
        collectionAssets = []
        nextCursor = nil
        assetsError = nil
        isLoadingAssets = true
        do {
            let response = try await client.listProjectAssets(id: collection.projectId)
            collectionAssets = response.items
            nextCursor = response.nextCursor
        } catch {
            if !APIError.isCancellation(error) {
                assetsError = "Couldn't load the project. \(APIError.said(error))"
            }
        }
        isLoadingAssets = false
    }

    public func loadNextPage() async {
        guard let client,
              let collection = openCollection,
              let cursor = nextCursor,
              !isLoadingAssets else { return }
        isLoadingAssets = true
        assetsError = nil
        do {
            let response = try await client.listProjectAssets(
                id: collection.projectId, after: cursor
            )
            collectionAssets.append(contentsOf: response.items)
            nextCursor = response.nextCursor
        } catch {
            if !APIError.isCancellation(error) {
                assetsError = "Couldn't load all of the project. \(APIError.said(error))"
            }
        }
        isLoadingAssets = false
    }

    /// List the rest of the open project.
    func loadRest() async {
        guard let client, let id = openCollection?.projectId, let cursor = nextCursor, !isLoadingAssets else { return }
        isLoadingAssets = true
        assetsError = nil
        defer { isLoadingAssets = false }
        let rest = await restOfList(after: cursor) { after in
            let page = try await client.listProjectAssets(id: id, after: after, limit: 500)
            return (page.items, page.nextCursor)
        }
        guard openCollection?.projectId == id else { return }
        collectionAssets += rest.items
        nextCursor = rest.next
        if let problem = rest.problem, !APIError.isCancellation(problem) {
            assetsError = "Couldn't load all of the project. \(APIError.said(problem))"
        }
    }

    public func closeDetail() {
        openCollection = nil
        collectionAssets = []
        nextCursor = nil
        assetsError = nil
    }

    // MARK: - CRUD

    public func createCollection(
        name: String,
        description: String? = nil,
        visibility: ProjectVisibility = .private,
        assetIds: [String]? = nil
    ) async -> Project? {
        guard let client else { return nil }
        do {
            let body = CreateProjectRequest(
                name: name,
                description: description,
                visibility: visibility,
                assetIds: assetIds
            )
            let created = try await client.createProject(body: body)
            collections.insert(created, at: 0)
            return created
        } catch {
            self.error = "Couldn't make the project: \(APIError.said(error))"
            return nil
        }
    }

    /// Make a project of these clips that everyone in the account can open, for
    /// its link to be sent. In the order they were taken: they come from a
    /// selection, which has none.
    public func share(_ assetIds: [String], as name: String) async throws -> Project {
        guard let client else { throw CollectionsError.noClient }
        let created = try await client.createProject(body: CreateProjectRequest(
            name: name, sortOrder: .takenAt, visibility: .shared, assetIds: assetIds))
        collections.insert(created, at: 0)
        return created
    }

    /// Whether "don't ask again until I sign out" can be offered beside a password.
    var remembersPassword: Bool { auth != nil }

    /// "Don't ask again until I sign out": nothing asks for the password after this.
    func rememberPassword(_ password: String) async throws {
        guard let auth else { throw CollectionsError.noClient }
        try await auth.rememberPassword(password)
    }

    /// Change who can open one of the person's own projects. Making it public is an account admin's, and the server
    /// asks for their password first: `APIError.passwordNeeded` without one.
    func change(_ project: Project, to visibility: ProjectVisibility, password: String? = nil) async throws -> Project {
        guard let client else { throw CollectionsError.noClient }
        let changed = try await client.updateProject(
            id: project.projectId, body: UpdateProjectRequest(visibility: visibility, currentPassword: password))
        if let index = collections.firstIndex(where: { $0.projectId == changed.projectId }) {
            collections[index] = changed
        }
        if openCollection?.projectId == changed.projectId { openCollection = changed }
        return changed
    }

    /// Save a search as a project: it holds the clips the search matches
    /// now and doesn't follow the search afterwards.
    public func createFromSearch(name: String, search: SavedQueryV2) async throws -> Project {
        guard let client else { throw CollectionsError.noClient }
        let created = try await client.createProject(
            body: CreateProjectRequest(name: name, fromSearch: search)
        )
        collections.insert(created, at: 0)
        return created
    }

    public func renameCollection(id: String, name: String) async {
        guard let client else { return }
        do {
            let updated = try await client.updateProject(
                id: id, body: UpdateProjectRequest(name: name)
            )
            if let idx = collections.firstIndex(where: { $0.projectId == id }) {
                collections[idx] = updated
            }
            if openCollection?.projectId == id {
                openCollection = updated
            }
        } catch {
            self.error = "Couldn't rename the project: \(APIError.said(error))"
        }
    }

    public func deleteCollection(id: String) async {
        guard let client else { return }
        do {
            try await client.deleteProject(id: id)
            collections.removeAll { $0.projectId == id }
            if openCollection?.projectId == id {
                closeDetail()
            }
        } catch {
            self.error = "Couldn't delete the project: \(APIError.said(error))"
        }
    }

    /// What adding clips to projects came to.
    public struct Added: Equatable, Sendable {
        /// What happened, to say when every project took them: "Added to Summer."
        public var done: String?
        /// Which projects refused, and why.
        public var problem: String?
        /// The projects that refused.
        public var refused: Set<String> = []
    }

    /// Add clips to projects. Adding is per project, so some can take them
    /// and others refuse: `Added` says which.
    public func add(assetIds: [String], to projectIds: Set<String>) async -> Added {
        guard let client else { return Added(problem: "Sign in again.", refused: projectIds) }
        var added: [String] = [], had: [String] = [], said: [String] = []
        var refused: Set<String> = []
        // In the list's order.
        for project in collections where projectIds.contains(project.projectId) {
            do {
                let count = try await client.addAssetsToProject(id: project.projectId, assetIds: assetIds)
                if count > 0 { added.append(project.name) } else { had.append(project.name) }
            } catch {
                refused.insert(project.projectId)
                said.append("Couldn't add to \(project.name): \(APIError.said(error))")
                continue
            }
            // Its count and cover changed. They're added even if this fails.
            if let refreshed = try? await client.getProject(id: project.projectId),
               let index = collections.firstIndex(where: { $0.projectId == project.projectId }) {
                collections[index] = refreshed
            }
        }
        var done: [String] = []
        if !added.isEmpty { done.append("Added to \(added.joinedAsText).") }
        if !had.isEmpty { done.append("Already in \(had.joinedAsText).") }
        return Added(done: done.isEmpty ? nil : done.joined(separator: " "),
                     problem: said.isEmpty ? nil : said.joined(separator: "\n"),
                     refused: refused)
    }

    public func removeAssets(collectionId: String, assetIds: [String]) async -> Int {
        guard let client else { return 0 }
        do {
            let removed = try await client.removeAssetsFromProject(id: collectionId, assetIds: assetIds)
            collectionAssets.removeAll { assetIds.contains($0.assetId) }
            // Refresh collection metadata
            if let idx = collections.firstIndex(where: { $0.projectId == collectionId }) {
                let refreshed = try await client.getProject(id: collectionId)
                collections[idx] = refreshed
            }
            return removed
        } catch {
            self.error = "Couldn't take them out of the project: \(APIError.said(error))"
            return 0
        }
    }

    // MARK: - Computed

    public var ownCollections: [Project] {
        collections.filter { $0.isOwn }
    }

    public var sharedCollections: [Project] {
        collections.filter { !$0.isOwn }
    }
}
