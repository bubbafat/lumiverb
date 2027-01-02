import Foundation
import LumiverbKit
import os
import Photos

/// iOS sending by itself, with the app closed: its background upload, which wakes a part of the app
/// (Sources/iOSUpload) to be given files. What a turn does is `HandOverTurn`; here it meets Photos.
@available(iOS 27.0, *)
enum HandOver {
    /// One turn. `waiting`: what's to go, when the app knows it. `ended`: told what iOS had finished with. Says whether
    /// iOS is to call again.
    static func run(_ setup: BackupSetup, _ waiting: [BackupItem]? = nil, for time: Duration = .seconds(25),
                    ended: (EndedUploads) -> Void = { _ in }) async throws -> Bool {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.allowsExpensiveNetworkAccess = setup.usesMobileData
        configuration.timeoutIntervalForRequest = 15
        configuration.waitsForConnectivity = false
        let session = URLSession(configuration: configuration)
        defer { session.finishTasksAndInvalidate() }
        let client = PhoneBackupClient(server: setup.server, key: setup.key, session: session)
        let over = try await uploads.letGo()
        ended(over)
        let turn = HandOverTurn(setup: setup, client: client, originals: PhotosOriginals(), uploads: uploads) { keep($0) }
        let result = try await turn.run(after: over, kept: try? Data(contentsOf: notes), for: time) {
            waiting ?? setup.queue.next(PhonePhotos.items().filter { setup.kinds.takes($0.kind) }, safe: [])
        }
        log.notice("iOS sent \(over.sent), refused \(over.refused.count), no answer \(over.missed.count); given \(result.given) more")
        return result.hasMore
    }

    /// iOS sends nothing more: the open app does it, or backup is off.
    static func callOff() async throws { try await uploads.callOff() }

    /// Lets iOS wake that part, over mobile data only when that's chosen. False when iOS won't.
    static func allow(usesMobileData: Bool) -> Bool {
        let library = PHPhotoLibrary.shared(), options = PHAssetResourceUploadJobOptions()
        options.preventsExpensiveNetworkAccess = !usesMobileData
        do {
            // After an update iOS goes on with the old copy of the app, and says nothing: off and on again.
            let copy = Bundle.main.bundleURL.path
            if library.uploadJobExtensionEnabled, UserDefaults.standard.string(forKey: copyKey) != copy {
                try library.disableUploadJobExtension()
            }
            if library.uploadJobExtensionEnabled {
                try library.setUploadJobExtensionOptions(options)
            } else {
                try library.enableUploadJobExtension(with: options)
            }
            UserDefaults.standard.set(copy, forKey: copyKey)
            return true
        } catch {
            // Always so in the simulator.
            log.error("iOS won't send by itself: \((error as NSError).domain, privacy: .public) \((error as NSError).code)")
            return false
        }
    }

    static func stop() async {
        try? await callOff()
        if PHPhotoLibrary.shared().uploadJobExtensionEnabled { try? PHPhotoLibrary.shared().disableUploadJobExtension() }
        try? FileManager.default.removeItem(at: notes)
    }

    private static let uploads = PhotosUploads()
    private static let copyKey = "backup.closed.copy"
    /// How many, and what went wrong. Never a file's name, an address or the key.
    private static let log = Logger(subsystem: "io.lumiverb.app", category: "backup")
    private static let notes = URL.cachesDirectory.appending(path: "phone-backup-hand-over.json")

    private static func keep(_ it: HandOverNotes) {
        try? it.data().write(to: notes, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }
}

private struct PhotosOriginals: OriginalFiles {
    func files(of photo: String) -> [(part: BackupPart, name: String, file: PHAssetResource)]? {
        PhonePhotos.asset(photo).map { PhonePhotos.originals($0).map { ($0.part, $0.file.originalFilename, $0.file) } }
    }

    func isBeingMade(_ photo: String) -> Bool { PhonePhotos.asset(photo).map(PhonePhotos.isBeingMade) ?? false }

    func size(of file: PHAssetResource) -> Int? {
        guard #available(iOS 27.0, *) else { return nil }
        return file.dataSize
    }

    func hash(_ file: PHAssetResource) async throws -> (sha: String, size: Int) { try await PhonePhotos.hash(file) }
}

/// iOS's list of upload jobs.
@available(iOS 27.0, *)
private struct PhotosUploads: UploadsByIOS {
    var limit: Int { PHAssetResourceUploadJob.jobLimit }

    func going() -> Set<String> { Set(jobs(.process).compactMap { $0.destination.url?.lastPathComponent }) }

    func give(_ files: [(to: URLRequest, file: PHAssetResource)]) async throws {
        try await PHPhotoLibrary.shared().performChanges {
            for (to, file) in files {
                _ = PHAssetResourceUploadJobChangeRequest.creationRequestForJob(destination: to, resource: file)
            }
        }
    }

    func letGo() async throws -> EndedUploads {
        let over = jobs(.acknowledge)
        guard !over.isEmpty else { return EndedUploads() }
        var ended = EndedUploads()
        for job in over {
            if job.state == .succeeded {
                ended.sent += 1
            } else if let photo = PHAssetResource.assetResource(forUploadJob: job)?.assetLocalIdentifier {
                ended.failed(photo, answer: job.responseHeaderFields)
            }
        }
        try await PHPhotoLibrary.shared().performChanges {
            for job in over { PHAssetResourceUploadJobChangeRequest(for: job)?.acknowledge() }
        }
        return ended
    }

    func callOff() async throws {
        let going = jobs(.process)
        if !going.isEmpty {
            try await PHPhotoLibrary.shared().performChanges {
                for job in going { PHAssetResourceUploadJobChangeRequest(for: job)?.cancel() }
            }
        }
        _ = try await letGo()
    }

    private func jobs(_ action: PHAssetResourceUploadJob.Action) -> [PHAssetResourceUploadJob] {
        let found = PHAssetResourceUploadJob.fetchJobs(action: action, options: nil)
        return (0..<found.count).map { found.object(at: $0) }
    }
}
