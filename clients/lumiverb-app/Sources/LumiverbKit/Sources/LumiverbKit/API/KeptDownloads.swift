import Foundation

/// Lumiverb's privacy policy (site/privacy/index.html).
public let privacyPolicyURL = URL(string: "https://lumiverb.io/privacy/")!

/// Copies of a server's pictures and answers a phone keeps besides the
/// app's own thumbnails: what the system keeps of every download by itself
/// (`URLCache`), and pictures written out to share or play. The privacy
/// policy says signing out removes them.
public enum KeptDownloads {
    /// What `removeAll` would free, in bytes. Not on the main thread.
    public static func size(
        web: URLCache = .shared,
        temporary: URL = FileManager.default.temporaryDirectory
    ) -> Int {
        let keys: Set<URLResourceKey> = [.fileSizeKey, .isRegularFileKey]
        var total = web.currentDiskUsage
        let files = FileManager.default.enumerator(at: temporary, includingPropertiesForKeys: Array(keys))
        while let file = files?.nextObject() as? URL {
            guard let values = try? file.resourceValues(forKeys: keys), values.isRegularFile == true else { continue }
            total += values.fileSize ?? 0
        }
        return total
    }

    /// `temporary` is the app's own temporary folder: everything in it goes.
    public static func removeAll(
        web: URLCache = .shared,
        temporary: URL = FileManager.default.temporaryDirectory
    ) {
        web.removeAllCachedResponses()
        let files = FileManager.default
        for file in (try? files.contentsOfDirectory(at: temporary, includingPropertiesForKeys: nil)) ?? [] {
            try? files.removeItem(at: file)
        }
    }
}
