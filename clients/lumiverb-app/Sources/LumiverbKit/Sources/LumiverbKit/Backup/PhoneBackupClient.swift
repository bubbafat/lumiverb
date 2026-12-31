import Foundation

/// One of a photo's files, as the server has it.
public struct SentFile: Decodable, Equatable, Sendable {
    public enum State: String, Decodable, Sendable {
        /// It wants the rest, from `received` on.
        case sending
        /// Every byte is there, and being read back from the disk.
        case checking
        case kept
    }

    public let fileId: String
    public let photo: String
    public let file: String
    public let size: Int
    public let received: Int
    public let state: State
    public let sha: String?
    /// Kept, and the same as the phone's. A photo is backed up once each of its files is, and never before.
    public let safe: Bool

    enum CodingKeys: String, CodingKey {
        case fileId = "file_id"
        case photo, file, size, received, state, sha, safe
    }
}

/// Whether phone backup is on at the server, and how iOS can send by itself.
public struct PhoneBackupHere: Decodable, Equatable, Sendable {
    public let phoneId: String
    public let name: String
    public let on: Bool
    public let libraryName: String?
    /// Nil: only the open app sends.
    public let backgroundPort: Int?

    enum CodingKeys: String, CodingKey {
        case phoneId = "phone_id"
        case name, on
        case libraryName = "library_name"
        case backgroundPort = "background_port"
    }
}

/// A file about to be sent, or gone on with.
public struct FileToSend: Encodable, Equatable, Sendable {
    public let photo: String
    public let file: BackupPart
    public let name: String
    public let size: Int
    public let takenAt: String?
    public let sha: String

    enum CodingKeys: String, CodingKey {
        case photo, file, name, size, sha
        case takenAt = "taken_at"
    }

    /// `takenAt` goes with the phone's offset from UTC there and then: it's the month the file is put under.
    public init(photo: String, file: BackupPart, name: String, size: Int, takenAt: Date?, zone: TimeZone = .current,
                sha: String) {
        self.photo = photo
        self.file = file
        self.name = name
        self.size = size
        self.takenAt = takenAt.map { date in
            let format = ISO8601DateFormatter()
            format.formatOptions = [.withInternetDateTime]
            format.timeZone = zone
            return format.string(from: date)
        }
        self.sha = sha
    }
}

/// Why a file, or everything, isn't going. The text is the server's own where it said something.
public enum BackupProblem: Error, Equatable, Sendable {
    /// Nobody answers there: off, or on another network. Tried again by itself.
    case unreachable
    /// The library's drive isn't connected, or it's full, or phone backup is off. Tried again by itself.
    case notNow(String)
    /// The phone's key ended: it's to be set up again.
    case setUpAgain
    /// Another connection took the file over, or the server has less than we thought: ask again, then go on.
    case askAgain
    /// This file won't go, whatever is tried.
    case refused(String)
}

/// What a phone asks of the server with its own key (`/v1/phone-backup`): it can send files and ask how they're
/// doing, and nothing else.
public struct PhoneBackupClient: Sendable {
    /// Small enough that a dropped connection costs little and the ring moves steadily, and one of the hash's blocks.
    public static let piece = 4 * 1024 * 1024
    public static let mostPhotos = 500

    private let server: URL
    private let key: String
    private let session: URLSession

    public init(server: URL, key: String, session: URLSession) {
        self.server = server
        self.key = key
        self.session = session
    }

    public func here() async throws -> PhoneBackupHere {
        try await ask("GET", "me")
    }

    /// The files of these photos that the server knows of.
    public func known(_ photos: [String]) async throws -> [SentFile] {
        var all: [SentFile] = []
        for from in stride(from: 0, to: photos.count, by: Self.mostPhotos) {
            let some = Array(photos[from..<min(from + Self.mostPhotos, photos.count)])
            let files: Files = try await ask("POST", "known", JSONEncoder().encode(["photos": some]))
            all += files.files
        }
        return all
    }

    public func begin(_ file: FileToSend) async throws -> SentFile {
        try await ask("POST", "files", JSONEncoder().encode(file))
    }

    /// The file's next bytes. The answer says how much the server has now.
    public func send(_ bytes: Data, of fileId: String, at offset: Int, isLast: Bool) async throws -> SentFile {
        var request = request("PATCH", "files/\(fileId)")
        request.setValue("application/octet-stream", forHTTPHeaderField: "Content-Type")
        request.setValue("\(offset)", forHTTPHeaderField: "Upload-Offset")
        request.setValue(isLast ? "?1" : "?0", forHTTPHeaderField: "Upload-Complete")
        return try await answer(to: request, with: bytes)
    }

    /// The phone's own hashes of files iOS sent by itself.
    public func agree(_ hashes: [(fileId: String, sha: String)]) async throws -> [SentFile] {
        let files = hashes.map { ["file_id": $0.fileId, "sha": $0.sha] }
        let answer: Files = try await ask("POST", "agreed", JSONEncoder().encode(["files": files]))
        return answer.files
    }

    // MARK: - Asking

    private struct Files: Decodable { let files: [SentFile] }

    private struct Refusal: Decodable {
        struct Said: Decodable { let code: String; let message: String }
        let error: Said
    }

    private func request(_ method: String, _ path: String) -> URLRequest {
        var request = URLRequest(url: server.appendingPathComponent("/v1/phone-backup/\(path)"))
        request.httpMethod = method
        request.setValue("Bearer \(key)", forHTTPHeaderField: "Authorization")
        request.setValue("\(AppAPI.number)", forHTTPHeaderField: AppAPI.header)
        return request
    }

    private func ask<T: Decodable>(_ method: String, _ path: String, _ body: Data? = nil) async throws -> T {
        var request = request(method, path)
        if body != nil { request.setValue("application/json", forHTTPHeaderField: "Content-Type") }
        return try await answer(to: request, with: body)
    }

    private func answer<T: Decodable>(to request: URLRequest, with body: Data?) async throws -> T {
        let data: Data, response: URLResponse
        do {
            if let body {
                (data, response) = try await session.upload(for: request, from: body)
            } else {
                (data, response) = try await session.data(for: request)
            }
        } catch {
            // Stopped by us (paused, or the app is closing) isn't the server's doing.
            if Task.isCancelled || (error as? URLError)?.code == .cancelled { throw CancellationError() }
            throw BackupProblem.unreachable
        }
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        if (200..<300).contains(status), let said = try? JSONDecoder().decode(T.self, from: data) { return said }
        throw Self.problem(status, (try? JSONDecoder().decode(Refusal.self, from: data))?.error.code,
                           (try? JSONDecoder().decode(Refusal.self, from: data))?.error.message)
    }

    static func problem(_ status: Int, _ code: String?, _ message: String?) -> BackupProblem {
        switch code {
        case "upload_gap", "sent_elsewhere": return .askAgain
        case "phone_backup_off", "library_away", "drive_full", "https_needed": return .notNow(message ?? "")
        case "kind_not_kept", "phone_file_keeps_changing", "too_large": return .refused(message ?? "")
        default: break
        }
        if status == 401 { return .setUpAgain }
        // Not Lumiverb's words, or its own trouble: a web page in front of it, a restart. It passes.
        if status >= 500 || status < 400 || code == nil { return .unreachable }
        return .refused(message ?? "")
    }
}
