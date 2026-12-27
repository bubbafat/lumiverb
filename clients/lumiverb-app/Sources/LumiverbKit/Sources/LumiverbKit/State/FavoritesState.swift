import Foundation

/// The person's favorites, in every library they can see, the latest taken first.
@MainActor
public final class FavoritesState: ObservableObject {
    @Published public private(set) var items: [QueryItem] = []
    @Published public private(set) var isLoading = false
    /// There are more than `items` has.
    @Published public private(set) var hasMore = false
    /// Why they didn't load, or not all of them, or those shown may be out of date.
    @Published public private(set) var error: String?

    /// How much of the list, which is by day, is here.
    public var listed: DaysListed {
        hasMore ? .upTo(items.last?.takenAt.flatMap(dayKey) ?? "") : .all
    }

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
        let isNew = items.isEmpty
        func say(_ what: String, _ problem: Error) {
            if !APIError.isCancellation(problem) { error = "\(what) \(APIError.said(problem))" }
        }
        do {
            let first = try await page(after: nil)
            guard loads == mine else { return [] }
            if isNew { (items, hasMore) = (first.items, first.next != nil) }
            let rest = if let next = first.next { await restOfList(after: next, page: page) } else {
                (items: [QueryItem](), next: String?.none, problem: Error?.none)
            }
            guard loads == mine else { return [] }
            if let problem = rest.problem {
                say(isNew ? "Couldn't load all of your favorites." : "Couldn't refresh your favorites.", problem)
                guard isNew else { return [] }
            }
            (items, hasMore) = (first.items + rest.items, rest.next != nil)
            return items.map(\.assetId)
        } catch {
            if loads == mine { say(isNew ? "Couldn't load your favorites." : "Couldn't refresh your favorites.", error) }
            return []
        }
    }
}
