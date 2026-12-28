import Foundation

/// The photo viewer's pages: the clips a sideways swipe moves through,
/// one to a page, the next one dragged in under the finger.
public enum PhotoPages {
    /// Black between two photos as one slides out and the next in, in points.
    public static let gap: CGFloat = 16

    /// The clips to page through with `open` showing: the list it is in,
    /// each clip once, or it alone when it is in none.
    ///
    /// Once each, because a list can name a clip twice (two faces of one
    /// group in the same photo) and a page is known by its clip.
    public static func pages(_ ids: [String], open: String?) -> [String] {
        guard let open else { return [] }
        var seen = Set<String>(minimumCapacity: ids.count)
        let once = ids.filter { seen.insert($0).inserted }
        return seen.contains(open) ? once : [open]
    }

    /// The clips to load ahead of a swipe: the next one first, as the
    /// likelier, then the one before.
    public static func ahead(of open: String, in pages: [String]) -> [String] {
        guard let at = pages.firstIndex(of: open) else { return [] }
        return [at + 1, at - 1].filter(pages.indices.contains).map { pages[$0] }
    }

    /// Whether going from the page showing to `to` slides backwards.
    ///
    /// `before` is the pages as they last were with `from` among them: a
    /// clip just trashed is in no list now, and where it was says which
    /// side its neighbour comes in from.
    public static func isBack(from: String?, to: String, before: [String], now: [String]) -> Bool {
        guard let from else { return false }
        for pages in [now, before] {
            if let start = pages.firstIndex(of: from), let end = pages.firstIndex(of: to) {
                return end < start
            }
        }
        return false
    }
}
