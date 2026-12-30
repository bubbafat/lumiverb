import Foundation

/// Full asset detail from `GET /v1/assets/{asset_id}`.
public struct AssetDetail: Decodable, Identifiable, Sendable {
    public let assetId: String
    public let libraryId: String
    public let relPath: String
    public let mediaType: String
    public let status: String
    public let proxyKey: String?
    public let thumbnailKey: String?
    public let videoPreviewKey: String?
    public let durationSec: Double?
    public let width: Int?
    public let height: Int?
    public let contentHash: String?
    public let exifExtractedAt: String?
    public let cameraMake: String?
    public let cameraModel: String?
    public let takenAt: String?
    public let gpsLat: Double?
    public let gpsLon: Double?
    public let gpsAccuracyM: Double?
    /// What the file doesn't say (ADR-017): a person's location, a guess or a
    /// suggestion, beside the file's GPS. Signed-in only.
    public let location: AssetLocation?
    public let iso: Int?
    public let exposureTimeUs: Int?
    public let aperture: Double?
    public let focalLength: Double?
    /// `focal_length_35mm`: the EXIF's own FocalLengthIn35mmFormat, where
    /// the camera wrote one. Spelled as the decoder spells it: turning
    /// snake case into camel case, it capitalizes the letter after a digit
    /// too. As `focalLength35mm` it was never read
    /// (`tests/test_app_details.py`).
    public let focalLength35Mm: Double?
    public let lensModel: String?
    public let flashFired: Bool?
    public let orientation: Int?
    public let aiDescription: String?
    public let aiTags: [String]?
    public let ocrText: String?
    public let transcriptSrt: String?
    public let transcriptLanguage: String?
    public let transcribedAt: String?
    public let note: String?
    public let noteAuthor: String?
    public let noteUpdatedAt: String?
    /// Faces found in it (nil: not looked for yet); a video's, the people seen.
    public let faceCount: Int?

    public var id: String { assetId }

    /// Whether this asset is a video.
    public var isVideo: Bool { mediaType == "video" }

    /// Camera description combining make and model.
    public var cameraDescription: String? {
        switch (cameraMake, cameraModel) {
        case let (make?, model?):
            // Avoid "Canon Canon EOS R5" — if model contains make, just use model
            if model.lowercased().hasPrefix(make.lowercased()) {
                return model
            }
            return "\(make) \(model)"
        case let (_, model?):
            return model
        case let (make?, _):
            return make
        default:
            return nil
        }
    }

    /// Human-readable exposure time (e.g., "1/250s").
    public var exposureDescription: String? { ClipFact.exposureText(us: exposureTimeUs) }

    /// Formatted dimensions string (e.g., "6000 x 4000").
    public var dimensionsDescription: String? {
        guard let w = width, let h = height else { return nil }
        return "\(w) x \(h)"
    }

    /// Human-readable file size from the rel_path filename.
    public var filename: String {
        (relPath as NSString).lastPathComponent
    }
}

/// A clip's location beyond the file's (ADR-017).
public struct AssetLocation: Decodable, Sendable, Equatable {
    public let lat: Double
    public let lon: Double
    /// 0 for a person's exact point.
    public let radiusM: Int
    /// "person", "time" (a guess) or "suggestion".
    public let source: String
    /// "applied" or "suggested".
    public let status: String
    public let basisSummary: String?
    public let setBy: String?
    public let setAt: String?
}
