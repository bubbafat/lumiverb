import Foundation

/// The projects that hold a clip someone asked to move to the trash: the
/// `details` of a 409 `in_projects`. Projects the person can't see are
/// counted, not named.
public struct ProjectUsage: Decodable, Equatable, Sendable {
    public struct Item: Decodable, Equatable, Sendable {
        public let name: String
        public let status: String
        public let inTrash: Bool
    }

    public let projects: [Item]
    public let otherProjects: Int

    /// What moving one clip to the trash means for the projects it's in.
    public var question: String {
        let named = projects.map { item in
            item.name + (item.inTrash ? " (in the trash)" : item.status == "archived" ? " (archived)" : "")
        }
        var parts = Array(named.prefix(3))
        if named.count > 3 {
            let more = "\(named.count - 3 + otherProjects) more"
            parts.append(otherProjects > 0 ? "\(more), including \(otherProjects) you can't see" : more)
        } else if otherProjects > 0 {
            parts.append(named.isEmpty
                         ? "\(otherProjects) project\(otherProjects == 1 ? "" : "s") you can't see"
                         : "\(otherProjects) more you can't see")
        }
        let those = projects.count + otherProjects == 1 ? "that project" : "those projects"
        return "It's in \(parts.joinedAsText). In the trash it's hidden there. "
            + "Once it's deleted for good, it leaves \(those)."
    }
}

public extension Array where Element == String {
    /// "Summer", "Summer and Family", "Summer, Family and Prints".
    var joinedAsText: String {
        guard count > 1, let last else { return first ?? "" }
        return dropLast().joined(separator: ", ") + " and " + last
    }
}
