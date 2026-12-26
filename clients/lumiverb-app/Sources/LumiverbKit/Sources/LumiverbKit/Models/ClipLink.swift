import Foundation

/// A clip's address in the web app: what Share sends. It opens whatever is at
/// the clip's path now, for anyone who can see its library (signed in, or
/// anyone if it's public); it gives nobody access, and the rest get the
/// sign-in page. It names the clip and not its path, which would show folder
/// and file names to whoever it's sent on to.
public enum ClipLink {
    /// A library's page, for whoever can see it, with what it's narrowed to:
    /// filters as the web app keeps them, so what matches when it's opened.
    public static func library(
        server: URL, libraryId: String, filters: [LeafFilter] = [], folder: String? = nil,
        sort: String? = nil, direction: String? = nil
    ) -> URL {
        let page = server.appendingPathComponent("libraries/\(libraryId)/browse")
        var asked = filtersToQueryItems(filters, sort: sort, direction: direction)
        if let folder { asked.insert(URLQueryItem(name: "path", value: folder), at: 0) }
        guard !asked.isEmpty, var parts = URLComponents(url: page, resolvingAgainstBaseURL: false) else { return page }
        parts.queryItems = asked
        // Left as it is by URLComponents, and a space to a web page: "iso:400+".
        parts.percentEncodedQuery = parts.percentEncodedQuery?.replacingOccurrences(of: "+", with: "%2B")
        return parts.url ?? page
    }

    /// A project: its page in the web app, or the one anyone can open when
    /// it's public.
    public static func project(server: URL, _ project: Project) -> URL {
        let page = project.parsedVisibility == .public ? "public/projects" : "projects"
        return server.appendingPathComponent("\(page)/\(project.projectId)")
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
