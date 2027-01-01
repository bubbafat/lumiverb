import Foundation

/// The photos on this phone, as a turn needs them.
public protocol OriginalFiles: Sendable {
    associatedtype File: Sendable

    /// A photo's original files. Nil for one that was deleted.
    func files(of photo: String) -> [(part: BackupPart, name: String, file: File)]?
    /// iOS hasn't finished making it: there's no original yet.
    func isBeingMade(_ photo: String) -> Bool
    /// Read as it lies on the phone. Throws for one that's only in iCloud.
    func hash(_ file: File) async throws -> (sha: String, size: Int)
}

/// The files iOS sends by itself: so many at a time, when it likes, going on by itself after a cut.
public protocol UploadsByIOS<File>: Sendable {
    associatedtype File: Sendable

    /// How many it takes, those it's finished with and we haven't let go among them.
    var limit: Int { get }
    /// Those on their way, by the server's id for each.
    func going() -> Set<String>
    func give(_ files: [(to: URLRequest, file: File)]) async throws
    /// Lets go of those it's finished with.
    func letGo() async throws -> EndedUploads
    /// Nothing more is sent. What had arrived of a big file stays at the server.
    func callOff() async throws
}

/// What iOS has finished with.
public struct EndedUploads: Equatable, Sendable {
    public var sent = 0
    /// Photos the server answered no to.
    public var refused: [String] = []
    /// Photos for which nobody answered, or the server said not now.
    public var missed: [String] = []

    public init(sent: Int = 0, refused: [String] = [], missed: [String] = []) {
        (self.sent, self.refused, self.missed) = (sent, refused, missed)
    }

    /// One that failed, by the headers of the answer there was, if any (names in lowercase, as iOS gives them).
    public mutating func failed(_ photo: String, answer: [String: String]?) {
        // About the file only when Lumiverb itself says no, and not when to try again (its drive is away or full).
        // While it restarts, nginx answers for it, with a page.
        let isNo = answer?["content-type"]?.hasPrefix("application/json") == true && answer?["retry-after"] == nil
        if isNo { refused.append(photo) } else { missed.append(photo) }
    }
}

/// One turn of giving iOS files to send with the app closed: by the part of the app that iOS wakes, or by the app as
/// it's left. Each file is begun at the server first, with its hash, as the open app does it.
public struct HandOverTurn<Originals: OriginalFiles, Uploads: UploadsByIOS>: Sendable where Originals.File == Uploads.File {
    public struct Result: Equatable, Sendable {
        /// There's more to do, or to wait for.
        public var hasMore = false
        public var given = 0
    }

    private let setup: BackupSetup
    private let client: PhoneBackupClient
    private let originals: Originals
    private let uploads: Uploads
    private let keep: @Sendable (HandOverNotes) -> Void

    /// `keep` is called as it goes: iOS may end a turn at any moment.
    public init(setup: BackupSetup, client: PhoneBackupClient, originals: Originals, uploads: Uploads,
                keep: @escaping @Sendable (HandOverNotes) -> Void) {
        (self.setup, self.client, self.originals, self.uploads, self.keep) = (setup, client, originals, uploads, keep)
    }

    /// `waiting`: what's to go, in its order. `kept`: the notes of the last turn. Throws the server's trouble, which
    /// ends the turn; trouble with one photo never does, and never holds up the others.
    public func run(after over: EndedUploads = EndedUploads(), kept: Data?, for time: Duration, now: Date = .now,
                    waiting: () -> [BackupItem]) async throws -> Result {
        let end = ContinuousClock.now + time
        let here = try await client.here()
        guard here.on, let library = here.libraryId, let port = here.backgroundPort else {
            try await uploads.callOff()
            return Result()
        }
        var notes = HandOverNotes(about: .init(phoneId: setup.phoneId, libraryId: library, kinds: setup.kinds),
                                  kept: kept, now: now)
        defer { keep(notes) }
        for photo in Set(over.refused) { notes.failed(photo, now: now) }
        for photo in Set(over.missed).subtracting(over.refused) { notes.missed(photo, now: now) }

        let all = waiting()
        notes.keep(only: Set(all.map(\.id)))
        let due = all.filter { notes.isDue($0, now: now) }
        var going = uploads.going(), result = Result()
        var room = uploads.limit - going.count, notTaken = 0
        // Where that port can't be reached, every file would fail, and be given again, for as long as that lasts.
        if !due.isEmpty, !(await client.isReached(at: port)) {
            throw BackupProblem.notNow("Port \(port) on your server can't be reached.")
        }
        for from in stride(from: 0, to: due.count, by: PhoneBackupClient.mostPhotos) {
            let some = due[from..<min(from + PhoneBackupClient.mostPhotos, due.count)]
            let known = Dictionary(grouping: try await client.known(some.map(\.id)), by: \.photo)
            for item in some {
                try Task.checkCancellation()
                // Room for all of a photo's files, or none: a Live Photo isn't to arrive without its moving part.
                guard room >= BackupPart.allCases.count, ContinuousClock.now < end else {
                    result.hasMore = true
                    return result
                }
                let new = try await begin(item, known[item.id] ?? [], going, &notes, now)
                let files = new.compactMap { begun, file in client.upload(of: begun, port: port).map { (to: $0, file: file) } }
                guard !files.isEmpty else { continue }
                do {
                    try await uploads.give(files)
                } catch {
                    // This one waits, and those behind it go on; unless iOS takes nothing at all now.
                    notes.failed(item.id, now: now)
                    notTaken += 1
                    if notTaken == 3 { throw error }
                    continue
                }
                going.formUnion(new.map(\.begun.fileId))
                room -= files.count
                result.given += files.count
            }
            keep(notes)
        }
        result.hasMore = !going.isEmpty || all.contains { notes.isSoon($0, now: now) }
        return result
    }

    /// A photo's files that are still to go, each begun at the server. None when it's safe, on its way, or in trouble.
    private func begin(_ item: BackupItem, _ there: [SentFile], _ going: Set<String>, _ notes: inout HandOverNotes,
                       _ now: Date) async throws -> [(begun: SentFile, file: Originals.File)] {
        guard let all = originals.files(of: item.id) else { return [] }
        let wanted = setup.kinds.parts(all.map(\.part), of: item.kind)
        switch BackupStanding(wanted, there) {
        case .safe:
            notes.isSafe(item)
            return []
        case .checking: return []
        case .begun: break
        }
        guard wanted.contains(where: { $0 != .adjustments }) else {
            if !originals.isBeingMade(item.id) { notes.failed(item.id, now: now) }
            return []
        }
        do {
            var new: [(SentFile, Originals.File)] = []
            for (part, name, file) in all where wanted.contains(part) {
                if let has = there.first(where: { $0.file == part.rawValue }),
                   has.safe || has.state == .checking || going.contains(has.fileId) { continue }
                let hash = try await hash(of: file, part, item, &notes)
                let begun = try await client.begin(FileToSend(
                    photo: item.id, file: part, name: name, size: hash.size, takenAt: item.takenAt, sha: hash.sha))
                if begun.state == .sending { new.append((begun, file)) }
            }
            return new
        } catch let problem as BackupProblem {
            switch problem {
            case .refused, .askAgain:
                notes.failed(item.id, now: now)
                return []
            case .unreachable, .notNow, .setUpAgain: throw problem
            }
        } catch {
            // Ended by iOS: the note that it was being read stays, so that a file too long for a turn ends only one.
            try Task.checkCancellation()
            notes.failed(item.id, now: now) // only in iCloud: the open app fetches it
            return []
        }
    }

    private func hash(of file: Originals.File, _ part: BackupPart, _ item: BackupItem,
                      _ notes: inout HandOverNotes) async throws -> HandOverNotes.Hashed {
        if let known = notes.hash(of: part, item) { return known }
        notes.willRead(item.id)
        if item.isVideo { keep(notes) } // a long one may be the last thing this turn does
        let (sha, size) = try await originals.hash(file)
        guard size > 0 else { throw BackupProblem.refused("") }
        return notes.didRead(part, of: item, sha: sha, size: size)
    }
}
