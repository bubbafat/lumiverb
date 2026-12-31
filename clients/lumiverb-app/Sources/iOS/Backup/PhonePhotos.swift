import Foundation
import LumiverbKit
import Photos

/// The photos and videos on this phone, and their original files.
enum PhonePhotos {
    /// Every one, but for those hidden in Photos. A burst's others are taken too: they're originals like the rest.
    static func items() -> [BackupItem] {
        let options = PHFetchOptions()
        options.includeAllBurstAssets = true
        options.includeAssetSourceTypes = [.typeUserLibrary]
        let found = PHAsset.fetchAssets(with: options)
        var items: [BackupItem] = []
        items.reserveCapacity(found.count)
        found.enumerateObjects { asset, _, _ in
            guard asset.mediaType == .image || asset.mediaType == .video else { return }
            items.append(BackupItem(id: asset.localIdentifier, kind: kind(asset), isVideo: asset.mediaType == .video,
                                    takenAt: asset.creationDate, bytes: guess(asset)))
        }
        return items
    }

    static func asset(_ id: String) -> PHAsset? {
        PHAsset.fetchAssets(withLocalIdentifiers: [id], options: nil).firstObject
    }

    private static func kind(_ asset: PHAsset) -> BackupKind {
        if asset.mediaSubtypes.contains(.photoScreenshot) { return .screenshot }
        if asset.mediaType == .image { return .photo }
        if #available(iOS 26.0, *), asset.mediaSubtypes.contains(.videoScreenRecording) { return .screenshot }
        return .video
    }

    /// Only to put the short videos before the long: asking Photos for every file's size takes minutes on a big
    /// library, and it says 0 for one that's in iCloud.
    private static func guess(_ asset: PHAsset) -> Int {
        guard asset.mediaType == .video else { return 0 }
        return Int(asset.duration * Double(asset.pixelWidth * asset.pixelHeight))
    }

    /// Its original files. What an edit made of them isn't one.
    static func originals(_ asset: PHAsset) -> [(part: BackupPart, file: PHAssetResource)] {
        PHAssetResource.assetResources(for: asset).compactMap { file in
            let part: BackupPart? = switch file.type {
            case .photo: .photo
            case .alternatePhoto: .raw
            case .video: .video
            case .audio: .audio
            case .pairedVideo: .liveVideo
            case .adjustmentData: .adjustments
            default: nil
            }
            return part.map { ($0, file) }
        }
    }

    /// Which files each of these has.
    static func parts(of ids: [String]) -> [String: [BackupPart]] {
        var all: [String: [BackupPart]] = [:]
        PHAsset.fetchAssets(withLocalIdentifiers: ids, options: nil).enumerateObjects { asset, _, _ in
            all[asset.localIdentifier] = originals(asset).map(\.part)
        }
        return all
    }

    /// The original on this phone's disk, fetched from iCloud when it's only there, with its hash and size.
    static func copy(_ file: PHAssetResource, usesMobileData: Bool) async throws -> (at: URL, sha: String, size: Int) {
        let at = folder.appending(path: UUID().uuidString)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        let options = PHAssetResourceRequestOptions()
        options.isNetworkAccessAllowed = true
        do {
            try await PHAssetResourceManager.default().writeData(for: file, toFile: at, options: options)
            let (sha, size) = try hash(at)
            return (at, sha, size)
        } catch {
            try? FileManager.default.removeItem(at: at)
            throw error
        }
    }

    /// Copies left by an app that was closed while it sent.
    static func removeCopies() {
        try? FileManager.default.removeItem(at: folder)
    }

    private static let folder = URL.temporaryDirectory.appending(path: "phone-backup")

    private static func hash(_ url: URL) throws -> (String, Int) {
        let file = try FileHandle(forReadingFrom: url)
        defer { try? file.close() }
        var hash = BlockHash()
        while let data = try file.read(upToCount: 4 * 1024 * 1024), !data.isEmpty {
            try Task.checkCancellation()
            hash.update(data)
        }
        return (hash.finish(), hash.size)
    }
}
