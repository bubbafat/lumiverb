import Foundation

/// A clip's address in the web app: what Share sends. It opens whatever is at
/// the clip's path now, for anyone who can see its library (signed in, or
/// anyone if it's public); it gives nobody access, and the rest get the
/// sign-in page. It names the clip and not its path, which would show folder
/// and file names to whoever it's sent on to.
public enum ClipLink {
    /// A library's page, for whoever can see it.
    public static func library(server: URL, libraryId: String) -> URL {
        server.appendingPathComponent("libraries/\(libraryId)/browse")
    }

    /// Its settings, for its editors and admins.
    public static func librarySettings(server: URL, libraryId: String) -> URL {
        server.appendingPathComponent("libraries/\(libraryId)/settings")
    }

    /// `server` is the address the app itself uses: the web app is there too.
    public static func url(server: URL, assetId: String, libraryId: String) -> URL {
        server.appendingPathComponent("libraries/\(libraryId)/browse")
            .appending(queryItems: [URLQueryItem(name: "asset", value: assetId)])
    }
}
