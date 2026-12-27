import Foundation

/// Clips like a picture that was sent, and where they were looked for.
public struct ClipsLike: Sendable {
    public let hits: [SimilarHit]
    /// The one library looked in, by a server that can't look in them all. Nil: every library the person can see.
    public let onlyIn: Library?
}

extension APIClient {
    /// Clips that look like a picture (a JPEG, as base64) or have the same people in them, in every library the person
    /// can see: the server settles which those are. An older server needs one named, so it's `library`, and the answer
    /// says so; without one there's nothing to look in.
    public func clipsLike(imageB64: String, limit: Int, orOnlyIn library: Library?) async throws -> ClipsLike {
        let everywhere = try await serverAPI().api >= AddedIn.picturesEverywhere
        guard everywhere || library != nil else { return ClipsLike(hits: [], onlyIn: nil) }
        let only = everywhere ? nil : library
        let found: ImageSimilarityResponse = try await post(
            "/v1/similar/search-by-image",
            body: ImageSimilarityRequest(libraryId: only?.libraryId, imageB64: imageB64, limit: limit)
        )
        return ClipsLike(hits: found.hits, onlyIn: only)
    }
}
