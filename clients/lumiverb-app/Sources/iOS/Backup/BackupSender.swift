import Foundation
import LumiverbKit
import Photos

/// Sends one photo or video, all its files, while the app is open.
struct BackupSender: Sendable {
    let client: PhoneBackupClient
    let kinds: BackupKinds
    let piece: PieceSize

    /// Returns once the server has every file and calls it safe (or, for a big one, is still reading it back:
    /// false). `progress`: the bytes the server has said it has, of how many.
    func send(_ item: BackupItem, progress: @escaping @Sendable (Int, Int) -> Void) async throws -> Bool {
        guard let asset = PhonePhotos.asset(item.id) else { return false } // deleted meanwhile
        let originals = PhonePhotos.originals(asset)
        let wanted = Set(kinds.parts(originals.map(\.part), of: item.kind))
        guard wanted.contains(where: { $0 != .adjustments }) else {
            // Just taken, and iOS is still making the picture: the original is there in a moment.
            throw PhonePhotos.isBeingMade(asset) ? BackupProblem.askAgain : .refused("Photos has no original of it.")
        }
        var safe = true, before = 0
        for (part, file) in originals where wanted.contains(part) {
            do {
                let sent = try await send(file, as: part, of: asset) { [before] has, size in
                    progress(before + has, before + size)
                }
                before += sent.size
                if part != .adjustments { safe = safe && sent.safe }
            } catch let problem as BackupProblem {
                // Apple's list of edits never holds up the photo.
                if case .refused = problem, part == .adjustments { continue }
                throw problem
            }
        }
        return safe
    }

    private func send(_ file: PHAssetResource, as part: BackupPart, of asset: PHAsset,
                      progress: @Sendable (Int, Int) -> Void) async throws -> SentFile {
        let original = try await PhonePhotos.original(file)
        defer { original.close() }
        guard original.size > 0 else { throw BackupProblem.refused("Photos gave an empty file.") }
        let wanted = FileToSend(photo: asset.localIdentifier, file: part, name: file.originalFilename, size: original.size,
                                takenAt: asset.creationDate, sha: original.sha)

        var sent = try await client.begin(wanted), asked = 0
        progress(sent.received, original.size)
        while sent.state == .sending {
            try Task.checkCancellation()
            do {
                let bytes = try await original.read(sent.received, await piece.bytes)
                // Photos gave less of it than before. (With all of it there, an empty piece asks the server to go on.)
                guard !bytes.isEmpty || sent.received >= original.size else { throw CocoaError(.fileReadCorruptFile) }
                sent = try await send(bytes, of: sent)
                asked = 0
            } catch BackupProblem.askAgain where asked < 5 {
                // A dropped connection's piece was still coming in, or the server has less than it said: begin says where
                // to go on from.
                asked += 1
                try await Task.sleep(for: .seconds(asked))
                sent = try await client.begin(wanted)
            }
            progress(sent.received, original.size)
        }
        return sent
    }

    private func send(_ bytes: Data, of file: SentFile) async throws -> SentFile {
        let began = ContinuousClock.now
        do {
            let sent = try await client.send(bytes, of: file.fileId, at: file.received)
            await piece.sent(bytes.count, in: (ContinuousClock.now - began) / .seconds(1))
            return sent
        } catch {
            await piece.startOver()
            throw error
        }
    }
}
