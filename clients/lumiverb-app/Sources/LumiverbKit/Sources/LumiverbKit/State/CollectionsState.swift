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

    /// The projects (`Loaded`): nil until the list is here.
    @Published public private(set) var projects = Loaded<TheList, [Project]>()
    /// The projects listed. Set to change what's listed: one made, renamed
    /// or deleted here.
    public var collections: [Project] {
        get { projects.items }
        set {
            // One made here before the list came is listed all the same.
            if !projects.change(for: .whole, { $0 = newValue }) { projects.ask(.whole, known: newValue) }
        }
    }
    @Published public var isLoadingList = false

    // MARK: - Detail

    @Published public var openCollection: Project?
    /// The open project's clips (`Loaded`), by project: nil until the first
    /// page is here.
    @Published public private(set) var assets = Loaded<String, [ProjectAsset]>()
    public var collectionAssets: [ProjectAsset] {
        get { assets.items }
        set { if let id = openCollection?.projectId { assets.change(for: id) { $0 = newValue } } }
    }
    /// A page of them is on its way.
    @Published public var isLoadingAssets = false
    @Published public var nextCursor: String?
    /// Why the open project's clips didn't load, or not all of them.
    public var assetsError: String? { assets.problem }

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
        projects.ask(.whole)
        do {
            projects.answer(try await client.listProjects(), for: .whole)
        } catch {
            let said = "Couldn't load your projects: \(APIError.said(error))"
            self.error = said
            projects.fail(said, for: .whole)
        }
        isLoadingList = false
    }

    // MARK: - Detail operations

    public func openCollectionDetail(_ collection: Project) async {
        guard let client else { return }
        let id = collection.projectId
        openCollection = collection
        // Another project's clips aren't this one's, and nor is "nothing":
        // not known until they come. Opened again, the same project keeps
        // what it lists until the new list is here.
        assets.ask(id)
        nextCursor = nil
        isLoadingAssets = true
        do {
            let response = try await client.listProjectAssets(id: id)
            // Another project was opened meanwhile: these aren't its clips.
            guard assets.answer(response.items, for: id) else { return }
            nextCursor = response.nextCursor
        } catch {
            if !APIError.isCancellation(error) {
                assets.fail("Couldn't load the project. \(APIError.said(error))", for: id)
            }
        }
        if assets.subject == id { isLoadingAssets = false }
    }

    public func loadNextPage() async {
        guard let client,
              let collection = openCollection,
              let cursor = nextCursor,
              !isLoadingAssets else { return }
        let id = collection.projectId
        isLoadingAssets = true
        assets.ask(id)
        do {
            let response = try await client.listProjectAssets(id: id, after: cursor)
            guard assets.add(response.items, for: id) else { return }
            nextCursor = response.nextCursor
        } catch {
            if !APIError.isCancellation(error) {
                assets.fail("Couldn't load all of the project. \(APIError.said(error))", for: id)
            }
        }
        if assets.subject == id { isLoadingAssets = false }
    }

    /// List the rest of the open project.
    func loadRest() async {
        guard let client, let id = openCollection?.projectId, let cursor = nextCursor, !isLoadingAssets else { return }
        isLoadingAssets = true
        assets.ask(id)
        defer { if assets.subject == id { isLoadingAssets = false } }
        let rest = await restOfList(after: cursor) { after in
            let page = try await client.listProjectAssets(id: id, after: after, limit: 500)
            return (page.items, page.nextCursor)
        }
        guard assets.add(rest.items, for: id) else { return }
        nextCursor = rest.next
        if let problem = rest.problem, !APIError.isCancellation(problem) {
            assets.fail("Couldn't load all of the project. \(APIError.said(problem))", for: id)
        }
    }

    public func closeDetail() {
        openCollection = nil
        assets.clear()
        nextCursor = nil
        isLoadingAssets = false // what's still on its way is for the project that was open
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
