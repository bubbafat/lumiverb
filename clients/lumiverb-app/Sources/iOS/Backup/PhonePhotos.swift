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
                                    isLive: asset.mediaSubtypes.contains(.photoLive), takenAt: asset.creationDate,
                                    bytes: guess(asset), changedAt: asset.modificationDate))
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

    /// What its original is called: the name it has on the server too.
    static func name(_ id: String) -> String? {
        asset(id).flatMap { originals($0).first { $0.part != .adjustments }?.file.originalFilename }
    }

    /// iOS lists a photo it's still processing with a stand-in for the original.
    static func isBeingMade(_ asset: PHAsset) -> Bool {
        PHAssetResource.assetResources(for: asset).contains { $0.type == .photoProxy }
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
    static func copy(_ file: PHAssetResource) async throws -> (at: URL, sha: String, size: Int) {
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
            throw isFull(error) ? BackupProblem.refused("There isn't enough free space on this iPhone.") : error
        }
    }

    /// The original's hash and size, read as it lies on this phone: nothing is copied or fetched. Throws for one that's
    /// only in iCloud.
    static func hash(_ file: PHAssetResource) async throws -> (sha: String, size: Int) {
        final class Reading: @unchecked Sendable {
            private let lock = NSLock()
            private var hash = BlockHash()
            private var request: PHAssetResourceDataRequestID?
            private var isCancelled = false

            func read(_ data: Data) { lock.withLock { hash.update(data) } }
            func end() -> (String, Int) { lock.withLock { (hash.finish(), hash.size) } }
            func began(_ id: PHAssetResourceDataRequestID) {
                if lock.withLock({ request = id; return isCancelled }) { PHAssetResourceManager.default().cancelDataRequest(id) }
            }
            func cancel() {
                if let id = lock.withLock({ isCancelled = true; return request }) { PHAssetResourceManager.default().cancelDataRequest(id) }
            }
        }
        let reading = Reading(), options = PHAssetResourceRequestOptions()
        options.isNetworkAccessAllowed = false
        return try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { (done: CheckedContinuation<(sha: String, size: Int), Error>) in
                reading.began(PHAssetResourceManager.default().requestData(for: file, options: options) {
                    reading.read($0)
                } completionHandler: { error in
                    if let error { done.resume(throwing: error) } else { done.resume(returning: reading.end()) }
                })
            }
        } onCancel: {
            reading.cancel()
        }
    }

    private static func isFull(_ error: Error) -> Bool {
        let error = error as NSError
        return switch error.domain {
        case PHPhotosErrorDomain: error.code == PHPhotosError.notEnoughSpace.rawValue
        case NSCocoaErrorDomain: error.code == NSFileWriteOutOfSpaceError
        case NSPOSIXErrorDomain: error.code == Int(ENOSPC)
        default: false
        }
    }

    /// Copies left by an app that was closed while it sent.
    static func removeCopies() {
        try? FileManager.default.removeItem(at: folder)
    }

    /// Not the temporary folder: what's in there counts as downloaded pictures, and goes when they're cleared
    /// (`KeptDownloads`).
    private static let folder = URL.cachesDirectory.appending(path: "phone-backup")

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

/// Which files each photo has, kept between launches: asking Photos takes some 4 ms a photo, minutes for a big library.
/// Asked again for one Photos has changed since. iOS may delete this file; then all of them are.
struct KnownParts: Codable {
    static let atOnce = 500

    private struct Entry: Codable {
        let parts: [BackupPart]
        let changedAt: Date?
    }

    private var photos: [String: Entry] = [:]

    subscript(item: BackupItem) -> [BackupPart]? {
        guard let entry = photos[item.id], entry.changedAt == item.changedAt else { return nil }
        return entry.parts
    }

    /// `parts` as Photos said them just now. None at all isn't kept: it's asked again.
    mutating func learn(_ items: [BackupItem], _ parts: [String: [BackupPart]]) {
        for item in items {
            photos[item.id] = parts[item.id].flatMap { $0.isEmpty ? nil : Entry(parts: $0, changedAt: item.changedAt) }
        }
    }

    static func load() -> KnownParts {
        guard let data = try? Data(contentsOf: file) else { return KnownParts() }
        return (try? JSONDecoder().decode(KnownParts.self, from: data)) ?? KnownParts()
    }

    func save() {
        try? JSONEncoder().encode(self).write(to: Self.file, options: .atomic)
    }

    static func remove() {
        try? FileManager.default.removeItem(at: file)
    }

    private static let file = URL.cachesDirectory.appending(path: "phone-backup-parts.json")
}
