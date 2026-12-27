import Foundation

/// A library as returned by `GET /v1/libraries`.
public struct Library: Decodable, Identifiable, Equatable, Sendable {
    public let libraryId: String
    public let name: String
    public let rootPath: String
    public let lastScanAt: String?
    public let status: String?
    public let isPublic: Bool?
    public let coverAssetId: String?
    /// The caller's role on it: "admin", "editor" or "viewer". Nil: their account's.
    public let role: String?
    /// Who reads its files: "server", or the id of a registered device.
    public let reader: String?
    /// No new or changed files are found in it until scans are resumed.
    public let scansPaused: Bool?
    /// What its reader last said; nil before it has.
    public let checkedIn: CheckedIn?

    public struct CheckedIn: Decodable, Equatable, Sendable {
        /// "scanning", "idle", "paused" or "away" (its files can't be reached).
        public let state: String
        public let lastFullScanAt: String?
    }

    public var id: String { libraryId }

    /// Its folder is the server's own, not one a registered device sees.
    public var isReadByServer: Bool { reader == nil || reader == "server" }

    /// Its folder is being read for the first time: more photos are coming.
    public var isReadingIn: Bool { checkedIn?.state == "scanning" && checkedIn?.lastFullScanAt == nil }
}

/// `GET /v1/libraries/{id}/revision`: how many photos and videos it has.
public struct LibraryRevision: Decodable, Sendable {
    public let revision: Int
    public let assetCount: Int
}

/// `GET /v1/libraries/{id}/people`: everyone in the account with their role on
/// it ("none": they don't see it). For its admins.
public struct LibraryAccess: Decodable, Sendable {
    public struct Person: Decodable, Identifiable, Sendable {
        public let userId: String
        public let email: String
        public let role: String
        public var id: String { userId }
    }

    public let people: [Person]

    /// Those who can open it.
    public var withAccess: [Person] { people.filter { $0.role != "none" } }
}

/// Response from `GET /v1/libraries` is a JSON array.
public typealias LibraryListResponse = Readable<Library>

/// The part of `GET /v1/tenant/settings` the apps use.
public struct AccountSettings: Decodable, Sendable {
    /// Whether a library's folder on the server may be chosen from here: on a
    /// Mac's Lumiverb, only on that Mac, at its own address (localhost).
    public let libraryFoldersHere: Bool?
}

/// The part of `GET /v1/system/network` the apps use.
public struct NetworkSettings: Decodable, Sendable {
    /// Where the computer Lumiverb is installed on opens it: localhost at
    /// this port. Nil where Lumiverb doesn't run its own web server.
    public let httpPort: Int?
}

/// Request body for `POST /v1/libraries`. APIClient's encoder converts the
/// camelCase field names to the snake_case the server expects.
public struct CreateLibraryRequest: Encodable, Sendable {
    public let name: String
    public let rootPath: String

    public init(name: String, rootPath: String) {
        self.name = name
        self.rootPath = rootPath
    }
}

/// Request body for `PATCH /v1/libraries/{id}`. All fields optional — the
/// server only updates fields that are explicitly present. Swift's default
/// `Encodable` skips `nil` fields entirely, which matches "don't touch this
/// attribute" semantics.
public struct LibraryUpdateRequest: Encodable, Sendable {
    public let name: String?
    public let rootPath: String?
    public let isPublic: Bool?

    public init(
        name: String? = nil,
        rootPath: String? = nil,
        isPublic: Bool? = nil
    ) {
        self.name = name
        self.rootPath = rootPath
        self.isPublic = isPublic
    }
}

// MARK: - Path filters (library-scoped)

/// Request body for `POST /v1/libraries/{id}/filters`.
///
/// `trashMatching` is only meaningful for `type = "exclude"` — when true,
/// any assets already indexed under the new pattern are soft-trashed at
/// filter-create time. The UI previews the count first so the user can
/// opt in explicitly.
public struct CreateLibraryFilterRequest: Encodable, Sendable {
    public let type: String   // "include" | "exclude"
    public let pattern: String
    public let trashMatching: Bool

    public init(type: String, pattern: String, trashMatching: Bool = false) {
        self.type = type
        self.pattern = pattern
        self.trashMatching = trashMatching
    }
}

/// Response from `POST /v1/libraries/{id}/filters`. Mirrors the server's
/// `LibraryFilterItemWithType` — includes the `type` discriminator (which
/// is absent in `FilterItem` because list responses split by type) and the
/// count of assets trashed by an exclude-with-trash_matching request.
public struct LibraryFilterItemWithType: Decodable, Sendable {
    public let filterId: String
    public let type: String
    public let pattern: String
    public let createdAt: String
    public let trashedCount: Int
}

/// Request body for `POST /v1/libraries/{id}/filters/preview`.
public struct PreviewFilterRequest: Encodable, Sendable {
    public let type: String
    public let pattern: String

    public init(type: String, pattern: String) {
        self.type = type
        self.pattern = pattern
    }
}

/// Response from `POST /v1/libraries/{id}/filters/preview`.
public struct PreviewFilterResponse: Decodable, Sendable {
    public let matchingAssetCount: Int
}
