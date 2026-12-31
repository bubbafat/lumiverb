import Foundation

/// What a photo or video on the phone is, for the switches in Settings › Backup.
public enum BackupKind: String, Codable, Sendable, CaseIterable {
    case photo, video
    /// A screenshot, or a screen recording.
    case screenshot
}

/// Which of a photo's files one is, as the server names them (`file`).
public enum BackupPart: String, Codable, Sendable, CaseIterable {
    case photo, raw, video, audio
    /// A Live Photo's moving part.
    case liveVideo = "live_video"
    /// Apple's list of the edits made (.AAE). Sent beside the photo, and never waited for: without it the original is
    /// still whole.
    case adjustments
}

/// Which kinds are backed up. All of them until someone turns one off.
public struct BackupKinds: Codable, Equatable, Sendable {
    public var photos: Bool
    /// As it was last set. Whether it counts now is `livePhotosOn`: with Photos off it's off too, and it's back as it
    /// was when Photos is.
    public var livePhotos: Bool
    public var videos: Bool
    public var screenshots: Bool

    public init(photos: Bool = true, livePhotos: Bool = true, videos: Bool = true, screenshots: Bool = true) {
        self.photos = photos
        self.livePhotos = livePhotos
        self.videos = videos
        self.screenshots = screenshots
    }

    public var livePhotosOn: Bool { photos && livePhotos }

    public func takes(_ kind: BackupKind) -> Bool {
        switch kind {
        case .photo: photos
        case .video: videos
        case .screenshot: screenshots
        }
    }

    /// Which of a photo's files go. A Live Photo's still goes without its moving part when Live Photos is off.
    public func parts(_ all: [BackupPart], of kind: BackupKind) -> [BackupPart] {
        guard takes(kind) else { return [] }
        return all.filter { $0 != .liveVideo || livePhotosOn }
    }
}
