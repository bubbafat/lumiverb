import Foundation

/// The photos on this phone, as a turn needs them.
public protocol OriginalFiles: Sendable {
    associatedtype File: Sendable

    /// A photo's original files. Nil for one that was deleted.
    func files(of photo: String) -> [(part: BackupPart, name: String, file: File)]?
    /// iOS hasn't finished making it: there's no original yet.
    func isBeingMade(_ photo: String) -> Bool
    /// As Photos says it, without reading the file. Nil when it doesn't.
    func size(of file: File) -> Int?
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

/// The videos iOS has been given: how many, and how many of their bytes the server hasn't got.
private struct VideosGoing {
    var count = 0, left = 0

    mutating func add(_ files: [SentFile]) {
        guard !files.isEmpty else { return }
        count += 1
        left += files.reduce(0) { $0 + $1.size - $1.received }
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
    /// iOS stops a long file midway and turns to the next it was given, and so on round: given every video, it has a
    /// little of each there for hours, and none of them whole. With this many bytes of them to send it has enough; with
    /// fewer, a fast connection would often wait for the next turn.
    private let enoughVideo = 2_000_000_000

    /// `keep` is called as it goes: iOS may end a turn at any moment.
    public init(setup: BackupSetup, client: PhoneBackupClient, originals: Originals, uploads: Uploads,
                keep: @escaping @Sendable (HandOverNotes) -> Void) {
        (self.setup, self.client, self.originals, self.uploads, self.keep) = (setup, client, originals, uploads, keep)
    }

    /// `waiting`: what's to go, in any order. `kept`: the notes of the last turn. Throws the server's trouble, which
    /// ends the turn; trouble with one photo never does, and never holds up the others.
    public func run(after over: EndedUploads = EndedUploads(), kept: Data?, for time: Duration, now: Date = .now,
                    waiting: () -> [BackupItem]) async throws -> Result {
        let end = ContinuousClock.now + time
        let here = try await client.here()
        guard here.on, let library = here.libraryId, let way = here.closed else {
            try await uploads.callOff()
            return Result()
        }
        var notes = HandOverNotes(
            about: .init(phoneId: setup.phoneId, libraryId: library, kinds: setup.kinds, limit: way.limit),
            kept: kept, now: now)
        defer { keep(notes) }
        for photo in Set(over.refused) { notes.failed(photo, now: now) }
        for photo in Set(over.missed).subtracting(over.refused) {
            notes.missed(photo, now: now, startsOver: way.limit != nil)
        }

        let all = waiting()
        notes.keep(only: Set(all.map(\.id)))
        var due = all.filter { notes.isDue($0, now: now) }
        var going = uploads.going(), result = Result()
        var room = uploads.limit - going.count, notTaken = 0
        // Where that port can't be reached, every file would fail, and be given again, for as long as that lasts. The
        // ordinary address has just answered.
        if case .onPort(let port) = way, !due.isEmpty, !(await client.isReached(at: port)) {
            throw BackupProblem.notNow("Port \(port) on your server can't be reached.")
        }
        // All the videos first: what the server has of each decides which goes next.
        var known = Dictionary(grouping: try await client.known(due.filter(\.isVideo).map(\.id)), by: \.photo)
        var videos = VideosGoing()
        for files in known.values { videos.add(files.filter { going.contains($0.fileId) }) }
        due = setup.queue.next(due, safe: [], shares: known.mapValues(\.share))
        for from in stride(from: 0, to: due.count, by: PhoneBackupClient.mostPhotos) {
            let some = due[from..<min(from + PhoneBackupClient.mostPhotos, due.count)]
            for file in try await client.known(some.filter { !$0.isVideo }.map(\.id)) {
                known[file.photo, default: []].append(file)
            }
            for item in some {
                try Task.checkCancellation()
                // Room for all of a photo's files, or none: a Live Photo isn't to arrive without its moving part.
                guard room >= BackupPart.allCases.count, ContinuousClock.now < end else {
                    result.hasMore = true
                    return result
                }
                let isEnough = item.isVideo && videos.count >= setup.videosWhenClosed && videos.left >= enoughVideo
                let new = try await begin(item, known[item.id] ?? [], going, upTo: way.limit, isEnough: isEnough,
                                          &notes, now)
                let files = new.compactMap { begun, file in client.upload(of: begun, way).map { (to: $0, file: file) } }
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
                if item.isVideo { videos.add(new.map(\.begun)) }
                room -= files.count
                result.given += files.count
            }
            keep(notes)
        }
        result.hasMore = !going.isEmpty || all.contains { notes.isSoon($0, now: now) }
        return result
    }

    /// A photo's files that are still to go, each begun at the server. None when it's safe, on its way, or in trouble,
    /// or when iOS has enough: the next turn comes once that has arrived. Nor when one of them is over `limit`: the
    /// open app sends them all, and none is begun here.
    private func begin(_ item: BackupItem, _ there: [SentFile], _ going: Set<String>, upTo limit: Int?, isEnough: Bool,
                       _ notes: inout HandOverNotes, _ now: Date) async throws
        -> [(begun: SentFile, file: Originals.File)] {
        guard let all = originals.files(of: item.id) else { return [] }
        let wanted = setup.kinds.parts(all.map(\.part), of: item.kind)
        switch BackupStanding(wanted, there) {
        case .safe:
            notes.isSafe(item)
            return []
        case .checking: return []
        case .begun: if isEnough { return [] }
        }
        guard wanted.contains(where: { $0 != .adjustments }) else {
            if !originals.isBeingMade(item.id) { notes.failed(item.id, now: now) }
            return []
        }
        do {
            let toGo = all.filter { part, _, _ in
                guard wanted.contains(part) else { return false }
                guard let has = there.first(where: { $0.file == part.rawValue }) else { return true }
                return !has.safe && has.state != .checking && !going.contains(has.fileId)
            }
            func isTooBig(_ size: Int?) -> Bool { limit.map { (size ?? 0) > $0 } ?? false }
            // Asked first, so that a long video isn't read only to find that out.
            if toGo.contains(where: { isTooBig(originals.size(of: $0.file)) }) {
                notes.isTooBig(item)
                return []
            }
            var read: [HandOverNotes.Hashed] = []
            for (part, _, file) in toGo {
                read.append(try await hash(of: file, part, item, &notes))
                if isTooBig(read.last?.size) {
                    notes.isTooBig(item)
                    return []
                }
            }
            var new: [(SentFile, Originals.File)] = []
            for ((part, name, file), hash) in zip(toGo, read) {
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
