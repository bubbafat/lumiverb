import Foundation

/// The person's favorites, in every library they can see, the latest taken first.
@MainActor
public final class FavoritesState: ObservableObject {
    @Published public private(set) var items: [QueryItem] = []
    @Published public private(set) var isLoading = false
    /// There are more than `items` has.
    @Published public private(set) var hasMore = false
    /// Why they didn't load, or not all of them.
    @Published public private(set) var error: String?

    private var loads = 0

    public init() {}

    /// List them again. Those shown stay until all of the new have come; with
    /// none shown, the first page comes at once. Returns what came.
    @discardableResult
    public func load(_ client: APIClient) async -> [String] {
        loads += 1
        let mine = loads
        isLoading = true
        error = nil
        defer { if loads == mine { isLoading = false } }
        func page(after cursor: String?) async throws -> (items: [QueryItem], next: String?) {
            var asked = [URLQueryItem(name: "f", value: "favorite:yes"), URLQueryItem(name: "limit", value: "500")]
            if let cursor { asked.append(URLQueryItem(name: "after", value: cursor)) }
            let answer: QueryResponse = try await client.get("/v1/query", queryItems: asked)
            return (answer.items, answer.nextCursor)
        }
        do {
            let first = try await page(after: nil)
            guard loads == mine else { return [] }
            let isNew = items.isEmpty
            if isNew { (items, hasMore) = (first.items, first.next != nil) }
            let rest = if let next = first.next { await restOfList(after: next, page: page) } else {
                (items: [QueryItem](), next: String?.none, problem: Error?.none)
            }
            guard loads == mine else { return [] }
            if isNew || rest.problem == nil { (items, hasMore) = (first.items + rest.items, rest.next != nil) }
            if let problem = rest.problem { throw problem }
            return items.map(\.assetId)
        } catch {
            if loads == mine, !APIError.isCancellation(error) {
                self.error = "Couldn't load your favorites. \(APIError.said(error))"
            }
            return []
        }
    }
}
