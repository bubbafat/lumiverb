import Foundation

/// A photo or video on the phone, with all its files: one line in the list, one ring.
public struct BackupItem: Identifiable, Equatable, Sendable {
    /// The photo's own id on the phone.
    public let id: String
    public let kind: BackupKind
    public let isVideo: Bool
    /// A Live Photo: a still with a moving part.
    public let isLive: Bool
    public let takenAt: Date?
    /// All its files together; 0 while it isn't known (a photo that's only in iCloud).
    public var bytes: Int
    /// When Photos last changed it in any way.
    public let changedAt: Date?

    public init(id: String, kind: BackupKind, isVideo: Bool, isLive: Bool = false, takenAt: Date?, bytes: Int,
                changedAt: Date? = nil) {
        self.id = id
        self.kind = kind
        self.isVideo = isVideo
        self.isLive = isLive
        self.takenAt = takenAt
        self.bytes = bytes
        self.changedAt = changedAt
    }
}

/// What the server has of a photo.
public enum BackupStanding: Equatable, Sendable {
    /// Every file it needs is kept there, and is the phone's.
    case safe
    /// All of it arrived, and the server is still reading some of it back.
    case checking
    /// This share of what was begun, and never all of it.
    case begun(Double)

    /// `needed` is the files that are to go. One Photos named none for is never safe.
    public init(_ needed: [BackupPart], _ files: [SentFile]) {
        // Apple's list of edits isn't waited for.
        let needed = needed.filter { $0 != .adjustments }
        let there = needed.map { part in files.first { $0.file == part.rawValue } }
        if !needed.isEmpty, there.allSatisfy({ $0?.safe == true }) {
            self = .safe
        } else if !needed.isEmpty, there.allSatisfy({ $0?.safe == true || $0?.state == .checking }) {
            self = .checking
        } else {
            self = .begun(min(files.share, 0.99))
        }
    }
}

extension [SentFile] {
    /// How much of these the server has, 0 to 1.
    var share: Double {
        let (has, size) = reduce((0, 0)) { ($0.0 + $1.received, $0.1 + $1.size) }
        return size > 0 ? Double(has) / Double(size) : 0
    }
}

/// How one is doing, and so its ring's color and what a press on it does.
public enum BackupStatus: Equatable, Sendable {
    case waiting
    /// How much of it the server has said it has, 0 to 1. Never what was only handed to the network.
    case working(Double)
    case paused(Double)
    case failed(String)
    case done
    case skipped

    public enum Press: Equatable, Sendable { case pause, resume, retry, sendNext, backUpAfterAll }

    public var press: Press? {
        switch self {
        case .waiting: .sendNext
        case .working: .pause
        case .paused: .resume
        case .failed: .retry
        case .done: nil
        case .skipped: .backUpAfterAll
        }
    }

    /// Whether it has an X. Once it's done it's done.
    public var canSkip: Bool {
        switch self {
        case .waiting, .working, .paused, .failed: true
        case .done, .skipped: false
        }
    }
}

/// What the person chose about single photos, and which go next. Kept on the phone; what's safe is the server's word.
public struct BackupQueue: Codable, Equatable, Sendable {
    /// Pressed while waiting: these go first, in the order they were pressed.
    public private(set) var first: [String] = []
    public private(set) var paused: Set<String> = []
    public private(set) var skipped: Set<String> = []
    /// Why each that failed did, until it's tried again. Not kept: the app, opened again, tries once more.
    public private(set) var failed: [String: String] = [:]

    private enum CodingKeys: String, CodingKey { case first, paused, skipped }

    public init() {}

    public mutating func press(_ press: BackupStatus.Press, on id: String) {
        switch press {
        case .pause:
            paused.insert(id)
            first.removeAll { $0 == id }
        case .resume, .retry, .sendNext:
            paused.remove(id)
            failed[id] = nil
            if !first.contains(id) { first.append(id) }
        case .backUpAfterAll:
            skipped.remove(id)
        }
    }

    public mutating func skip(_ id: String) {
        forget(id)
        skipped.insert(id)
    }

    public mutating func fail(_ id: String, _ why: String) {
        failed[id] = why
        first.removeAll { $0 == id }
    }

    /// It's safe, or no longer on the phone: nothing is left to say of it.
    public mutating func forget(_ id: String) {
        first.removeAll { $0 == id }
        paused.remove(id)
        skipped.remove(id)
        failed[id] = nil
    }

    /// `share`: how much of it the server has, 0 to 1. `sending`: a file of it is on its way now.
    public func status(of id: String, safe: Bool, share: Double, sending: Bool) -> BackupStatus {
        if safe { return .done }
        if skipped.contains(id) { return .skipped }
        if paused.contains(id) { return .paused(share) }
        if let why = failed[id] { return .failed(why) }
        return sending ? .working(share) : .waiting
    }

    /// What's to be sent, in order: those pressed; photos, the newest first; then videos, the one with the least left
    /// first, so that one that's begun gets there, and an hour of ProRes doesn't hold up everything else. `shares`: how
    /// much of each the server has, 0 to 1.
    public func next(_ items: [BackupItem], safe: Set<String>, shares: [String: Double] = [:]) -> [BackupItem] {
        let place = Dictionary(uniqueKeysWithValues: first.enumerated().map { ($1, $0) })
        func left(_ item: BackupItem) -> Double { Double(item.bytes) * (1 - (shares[item.id] ?? 0)) }
        return items
            .filter { !safe.contains($0.id) && !paused.contains($0.id) && !skipped.contains($0.id) && failed[$0.id] == nil }
            .sorted { a, b in
                switch (place[a.id], place[b.id]) {
                case let (x?, y?): return x < y
                case (_?, nil): return true
                case (nil, _?): return false
                case (nil, nil): break
                }
                if a.isVideo != b.isVideo { return !a.isVideo }
                if a.isVideo, case let (x, y) = (left(a), left(b)), x != y { return x < y }
                let (x, y) = (a.takenAt ?? .distantPast, b.takenAt ?? .distantPast)
                return x == y ? a.id < b.id : x > y
            }
    }
}
