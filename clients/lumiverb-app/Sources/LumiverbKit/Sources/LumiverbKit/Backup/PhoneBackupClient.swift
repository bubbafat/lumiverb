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

/// Whether phone backup is on at the server.
public struct PhoneBackupHere: Decodable, Equatable, Sendable {
    public let phoneId: String
    public let name: String
    public let on: Bool
    public let libraryId: String?
    public let libraryName: String?
    /// Where iOS can send to by itself, on the same host. None: there's no such port.
    public let backgroundPort: Int?
    /// The biggest file, in bytes, that iOS can send by itself to the server's ordinary address. None: none.
    public let backgroundLimit: Int?

    enum CodingKeys: String, CodingKey {
        case phoneId = "phone_id"
        case name, on
        case libraryId = "library_id"
        case libraryName = "library_name"
        case backgroundPort = "background_port"
        case backgroundLimit = "background_limit"
    }

    /// Where iOS sends by itself. None: only the open app sends.
    public var closed: SendsClosed? {
        backgroundPort.map(SendsClosed.onPort) ?? backgroundLimit.map(SendsClosed.upTo)
    }
}

/// Where iOS sends by itself, with the app closed.
public enum SendsClosed: Equatable, Sendable {
    /// To a port the server has for it: a file of any size, gone on with after a cut.
    case onPort(Int)
    /// To the server's ordinary address, each file in one request of up to so many bytes. After a cut it starts over.
    case upTo(Int)

    /// The biggest file that can go there. None: any.
    public var limit: Int? {
        if case .upTo(let bytes) = self { return bytes }
        return nil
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
    public func send(_ bytes: Data, of fileId: String, at offset: Int) async throws -> SentFile {
        var request = request("PATCH", "files/\(fileId)")
        request.setValue("application/octet-stream", forHTTPHeaderField: "Content-Type")
        request.setValue("\(offset)", forHTTPHeaderField: "Upload-Offset")
        return try await answer(to: request, with: bytes)
    }

    /// What iOS is given to send a file by itself, once it's begun: the file's own address.
    public func upload(of file: SentFile, _ way: SendsClosed) -> URLRequest? {
        guard let url = address(file.fileId, way) else { return nil }
        var request = AppAPI.request("PUT", url, token: key)
        request.setValue("application/octet-stream", forHTTPHeaderField: "Content-Type")
        return request
    }

    /// Whether iOS would reach that port from here: the question it asks first itself, without the phone's key.
    func isReached(at port: Int) async -> Bool {
        guard let url = address("", .onPort(port)) else { return false }
        let answer = try? await session.data(for: AppAPI.request("OPTIONS", url, token: nil))
        return (answer?.1 as? HTTPURLResponse)?.statusCode == 200
    }

    private func address(_ file: String, _ way: SendsClosed) -> URL? {
        guard var parts = URLComponents(url: server, resolvingAgainstBaseURL: false) else { return nil }
        if case .onPort(let port) = way { (parts.scheme, parts.port) = ("https", port) }
        parts.path = "/v1/phone-backup/files/\(file)"
        return parts.url
    }

    // MARK: - Asking

    private struct Files: Decodable { let files: [SentFile] }

    private struct Refusal: Decodable {
        struct Said: Decodable { let code: String; let message: String }
        let error: Said
    }

    private func request(_ method: String, _ path: String) -> URLRequest {
        AppAPI.request(method, server.appendingPathComponent("/v1/phone-backup/\(path)"), token: key)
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
