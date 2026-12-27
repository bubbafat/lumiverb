import Foundation

/// The rest of a list, to put in together: a grid by day puts it in among what
/// it shows, so page by page the photos would keep moving under a finger.
/// When a page doesn't come, `next` is where to go on from.
@MainActor func restOfList<Item>(
    after cursor: String, page: (String) async throws -> (items: [Item], next: String?)
) async -> (items: [Item], next: String?, problem: Error?) {
    var items: [Item] = []
    var next: String? = cursor
    while let after = next {
        do {
            let more = try await page(after)
            items += more.items
            next = more.next
        } catch {
            return (items, next, error)
        }
    }
    return (items, nil, nil)
}
