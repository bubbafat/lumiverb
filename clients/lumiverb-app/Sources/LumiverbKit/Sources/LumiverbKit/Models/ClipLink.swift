import Foundation

/// A clip's address in the web app: what Share sends. It gives nobody
/// access. Someone who can already see the clip gets it, signed in or in a
/// public library or project; anyone else gets the sign-in page.
public enum ClipLink {
    /// `server` is the address the app itself uses: the web app is there too.
    /// `publicProjectId` is the public project the clip was opened from, whose
    /// page opens for anyone even when the clip's library isn't public.
    public static func url(
        server: URL, assetId: String, libraryId: String, publicProjectId: String? = nil
    ) -> URL {
        let page = publicProjectId.map { "public/projects/\($0)" } ?? "libraries/\(libraryId)/browse"
        return server.appendingPathComponent(page)
            .appending(queryItems: [URLQueryItem(name: "asset", value: assetId)])
    }
}
