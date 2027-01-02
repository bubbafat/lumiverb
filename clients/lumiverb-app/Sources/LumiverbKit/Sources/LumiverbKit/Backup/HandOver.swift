import Foundation

/// What the part of the app that iOS wakes keeps between its turns, each of which iOS may end at any moment: which
/// photos are known to be safe, the hash of a file it has read, and which photos gave trouble and when they're to be
/// tried again. Only to save work: lost (iOS clears such files), all of it is found out again.
public struct HandOverNotes: Codable, Equatable, Sendable {
    /// Whose notes: for another phone, library, choice of kinds or limit they say nothing.
    public struct About: Codable, Equatable, Sendable {
        let phoneId: String
        let libraryId: String
        let kinds: BackupKinds
        /// The biggest file iOS can send there.
        let limit: Int?

        public init(phoneId: String, libraryId: String, kinds: BackupKinds, limit: Int? = nil) {
            self.phoneId = phoneId
            self.libraryId = libraryId
            self.kinds = kinds
            self.limit = limit
        }
    }

    public struct Hashed: Codable, Equatable, Sendable {
        public let sha: String
        public let size: Int
        let changedAt: Date?
    }

    private struct Trouble: Codable, Equatable {
        var times: Int
        var until: Date
        /// How often in a row nobody answered, where each time it's sent from its beginning.
        var misses = 0
    }

    public private(set) var about: About
    private var safe: [String: Date] = [:]
    private var tooBig: [String: Date] = [:]
    private var hashes: [String: [BackupPart: Hashed]] = [:]
    private var troubles: [String: Trouble] = [:]
    /// The photo whose files are being read. Still here at the next turn: reading it is what the last one ended on.
    private var reading: String?

    public init(about: About) { self.about = about }

    /// What was kept, or nothing when it's about something else.
    public init(about: About, kept: Data?, now: Date = .now) {
        self.about = about
        guard let kept, let notes = try? JSONDecoder().decode(HandOverNotes.self, from: kept), notes.about == about
        else { return }
        self = notes
        if let reading { failed(reading, now: now) }
    }

    public func data() throws -> Data { try JSONEncoder().encode(self) }

    /// Whether this one needs looking at now: not known to be safe as it is, nor too big for iOS to send there, and not
    /// waiting after trouble.
    public func isDue(_ item: BackupItem, now: Date = .now) -> Bool {
        if let at = safe[item.id] ?? tooBig[item.id], at == (item.changedAt ?? .distantPast) { return false }
        if let trouble = troubles[item.id], trouble.until > now { return false }
        return true
    }

    /// Held back after trouble, and for an hour at most: worth being woken for. What waits longer is looked at when
    /// there's a new photo, or the app is opened.
    public func isSoon(_ item: BackupItem, now: Date = .now) -> Bool {
        guard let until = troubles[item.id]?.until else { return false }
        return until > now && until <= now + 3600
    }

    /// Nothing is kept of photos that aren't among these: deleted, or not to be backed up.
    public mutating func keep(only ids: Set<String>) {
        safe = safe.filter { ids.contains($0.key) }
        tooBig = tooBig.filter { ids.contains($0.key) }
        hashes = hashes.filter { ids.contains($0.key) }
        troubles = troubles.filter { ids.contains($0.key) }
    }

    public mutating func isSafe(_ item: BackupItem) {
        forget(item.id)
        safe[item.id] = item.changedAt ?? .distantPast
    }

    /// Left for the open app, which sends a file of any size.
    public mutating func isTooBig(_ item: BackupItem) {
        forget(item.id)
        tooBig[item.id] = item.changedAt ?? .distantPast
    }

    /// Something was wrong with this one alone: the others go on, and it's tried again in 15 minutes, an hour, four,
    /// then once a day.
    public mutating func failed(_ id: String, now: Date = .now) {
        let times = (troubles[id]?.times ?? 0) + 1
        let wait = min(15 * 60 * pow(4, Double(times - 1)), 24 * 3600)
        troubles[id] = Trouble(times: times, until: now + wait)
        hashes[id] = nil // read again then: it may be what was wrong
        if reading == id { reading = nil }
    }

    /// Nobody answered when iOS sent it, or the server couldn't take anything then. That says nothing of this photo:
    /// it's given again in five minutes. Where that sends all of it again (`startsOver`), it's less and less often after
    /// the third time: a connection that can't get it there in one go would be busy with it, and use data, for good.
    public mutating func missed(_ id: String, now: Date = .now, startsOver: Bool = false) {
        let misses = startsOver ? (troubles[id]?.misses ?? 0) + 1 : 0
        let wait = misses <= 3 ? 5 * 60 : min(15 * 60 * pow(4, Double(misses - 4)), 24 * 3600)
        troubles[id] = Trouble(times: troubles[id]?.times ?? 0, until: now + wait, misses: misses)
    }

    public mutating func willRead(_ id: String) { reading = id }

    public func hash(of part: BackupPart, _ item: BackupItem) -> Hashed? {
        guard let hashed = hashes[item.id]?[part], hashed.changedAt == item.changedAt else { return nil }
        return hashed
    }

    public mutating func didRead(_ part: BackupPart, of item: BackupItem, sha: String, size: Int) -> Hashed {
        let hashed = Hashed(sha: sha, size: size, changedAt: item.changedAt)
        hashes[item.id, default: [:]][part] = hashed
        reading = nil
        return hashed
    }

    private mutating func forget(_ id: String) {
        hashes[id] = nil
        troubles[id] = nil
        safe[id] = nil
        tooBig[id] = nil
        if reading == id { reading = nil }
    }
}

/// What the part that iOS wakes did last, for the app to show. Each writes only its own of these in the keychain,
/// which is all the two share.
public struct HandOverReport: Codable, Equatable, Sendable {
    public var ranAt: Date
    /// When iOS last finished sending a file.
    public var sentAt: Date?
    /// Why it couldn't hand iOS anything: the server's own words, or ours.
    public var problem: String?

    public init(ranAt: Date, sentAt: Date? = nil, problem: String? = nil) {
        self.ranAt = ranAt
        self.sentAt = sentAt
        self.problem = problem
    }

    static let storeKey = "phone_backup_closed"

    public static func load(from store: TokenStore) -> HandOverReport? {
        guard let text = try? store.read(key: storeKey) else { return nil }
        return try? JSONDecoder().decode(HandOverReport.self, from: Data(text.utf8))
    }

    public func save(to store: TokenStore) {
        guard let data = try? JSONEncoder().encode(self) else { return }
        try? store.save(key: Self.storeKey, value: String(decoding: data, as: UTF8.self))
    }

    public static func remove(from store: TokenStore) { try? store.delete(key: storeKey) }
}

/// The open app sends by itself, so nothing is to be handed to iOS meanwhile. Said again every half minute: an app
/// that's swiped away, or crashes, never says it closed, and iOS's part waits until this no longer counts.
public enum AppIsOpen {
    static let storeKey = "phone_backup_open"
    public static let again: Duration = .seconds(30)
    static let counts: TimeInterval = 75

    public static func say(to store: TokenStore, now: Date = .now) {
        try? store.save(key: storeKey, value: "\(now.timeIntervalSince1970)")
    }

    public static func over(in store: TokenStore) { try? store.delete(key: storeKey) }

    public static func isSaid(in store: TokenStore, now: Date = .now) -> Bool {
        guard let at = (try? store.read(key: storeKey)).flatMap(Double.init) else { return false }
        return abs(now.timeIntervalSince1970 - at) < counts
    }
}
