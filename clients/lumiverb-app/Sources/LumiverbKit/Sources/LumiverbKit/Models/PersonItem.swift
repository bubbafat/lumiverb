import Foundation

// MARK: - Person

/// A person from `GET /v1/people`.
public struct PersonItem: Decodable, Identifiable, Hashable, Sendable {
    public let personId: String
    public let displayName: String
    public let faceCount: Int
    public let representativeFaceId: String?
    public let representativeAssetId: String?
    public let confirmationCount: Int
    /// Whether you may rename, merge, delete or restore them: every face of
    /// theirs is in a library you edit.
    public let canEdit: Bool

    public var id: String { personId }
}

extension PersonItem {
    /// How many people a name box offers under it.
    public static let offered = 4

    /// The people named like what's typed in a name box, nearest first: the
    /// name itself, names that start with it, names a word of which starts
    /// with it, names it's in, then the near misses (`GET /v1/people` with
    /// `order=match`). A server from before that is asked what it knows: the
    /// names it's in, most photos first. No one when nothing is typed or the
    /// server can't be asked.
    public static func named(like typed: String, client: APIClient?, limit: Int = offered) async -> [PersonItem] {
        let asked = typed.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let client, !asked.isEmpty, let server = try? await client.serverAPI() else { return [] }
        var query = ["q": asked, "limit": String(limit)]
        if server.api >= AddedIn.namesNearest { query["order"] = "match" }
        let found: PersonListResponse? = try? await client.get("/v1/people", query: query)
        return found?.items ?? []
    }

    /// For a name box's `.task(id: typed)`: the people named like what's
    /// typed, asked for once the typing pauses. nil when a later letter took
    /// over meanwhile (the task was cancelled): what's shown stays as it is.
    public static func named(likeTyped typed: String, client: APIClient?) async -> [PersonItem]? {
        guard !typed.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return [] }
        try? await Task.sleep(for: .milliseconds(250))
        guard !Task.isCancelled else { return nil }
        let found = await named(like: typed, client: client)
        return Task.isCancelled ? nil : found
    }

    /// Whether this is their name, as names are compared: no case, no
    /// accents, one space between words.
    public func isNamed(_ typed: String) -> Bool {
        let name = Self.plain(displayName)
        return !name.isEmpty && name == Self.plain(typed)
    }

    static func plain(_ name: String) -> String {
        name.folding(options: [.caseInsensitive, .diacriticInsensitive, .widthInsensitive], locale: nil)
            .split(whereSeparator: \.isWhitespace).joined(separator: " ")
    }

    /// The person who has this name already, if one does (the one in most
    /// photos: the server puts them first). Typing a name someone has means them.
    public static func whoIs(_ typed: String, client: APIClient?) async -> PersonItem? {
        await named(like: typed, client: client).first { $0.isNamed(typed) }
    }

    /// The name a name box offers to make a new person of: what's typed, when
    /// none of `people` (the ones listed under the box) has that name. nil when
    /// nothing is typed, or someone listed has it: their own row is the one to pick.
    public static func newName(typed: String, among people: [PersonItem]) -> String? {
        let name = typed.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !name.isEmpty, !people.contains(where: { $0.isNamed(name) }) else { return nil }
        return name
    }
}

/// Response from `GET /v1/people` and `GET /v1/people/dismissed`.
public struct PersonListResponse: Decodable, Sendable {
    @Readable public private(set) var items: [PersonItem]
    public let nextCursor: String?
}

// MARK: - Person mutation requests

/// Body for `POST /v1/people`.
///
/// Optionally pre-assigns the new person to a set of faces (used by the
/// "name this cluster" flow that creates a new person from a whole cluster
/// at once). Pass an empty / nil array to create an empty person.
public struct PersonCreateRequest: Encodable, Sendable {
    public let displayName: String
    public let faceIds: [String]?

    public init(displayName: String, faceIds: [String]? = nil) {
        self.displayName = displayName
        self.faceIds = faceIds
    }
}

/// Body for `PATCH /v1/people/{person_id}`.
public struct PersonUpdateRequest: Encodable, Sendable {
    public let displayName: String

    public init(displayName: String) {
        self.displayName = displayName
    }
}

/// Body for `POST /v1/people/{person_id}/merge` — merge `sourcePersonId`
/// *into* the URL person, then delete the source.
public struct MergeRequest: Encodable, Sendable {
    public let sourcePersonId: String

    public init(sourcePersonId: String) {
        self.sourcePersonId = sourcePersonId
    }
}

/// Body for `POST /v1/people/{person_id}/undismiss`. Restoring a dismissed
/// person requires giving them a real display name.
public struct UndismissRequest: Encodable, Sendable {
    public let displayName: String

    public init(displayName: String) {
        self.displayName = displayName
    }
}

// MARK: - Person faces

/// One face attached to a person — used by both
/// `GET /v1/people/{id}/faces` and `GET /v1/faces/clusters/{i}/faces`.
/// Server-side this is the `PersonFaceItem` Pydantic model and the
/// `ClusterFacesResponse.items` list reuses it directly.
public struct PersonFaceItem: Decodable, Identifiable, Sendable {
    public let faceId: String
    public let assetId: String
    public let boundingBox: FaceBoundingBox?
    public let detectionConfidence: Float?
    public let relPath: String?
    public let takenAt: String?  // ISO 8601, used by client-side date grouping
    /// "image" or "video" (older servers don't say).
    public let mediaType: String?
    /// A video's face (the person seen there): the moment its crop is from, ms.
    public let frameMs: Int?
    /// Every moment the person was seen at, ms, in order (a cluster's sample doesn't say).
    public let seenMs: [Int]?

    public var id: String { faceId }

    /// Whether the face is a person seen in a video.
    public var isVideo: Bool { mediaType == "video" || frameMs != nil }
}

/// Response from `GET /v1/people/{person_id}/faces`. Cursor-paginated.
public struct PersonFacesResponse: Decodable, Sendable {
    @Readable public private(set) var items: [PersonFaceItem]
    public let nextCursor: String?
}

// MARK: - Nearest people

/// One row from `GET /v1/people/{id}/nearest` and
/// `GET /v1/faces/clusters/{i}/nearest-people`. Both endpoints sort by
/// `distance` ascending (closest = best match), so the natural order is
/// already the most-likely-match-first list to display.
public struct NearestPersonItem: Decodable, Identifiable, Sendable {
    public let personId: String
    public let displayName: String
    public let faceCount: Int
    public let distance: Float

    public var id: String { personId }
}
