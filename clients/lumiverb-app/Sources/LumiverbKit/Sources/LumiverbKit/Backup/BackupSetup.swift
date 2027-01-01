import Foundation

/// This phone's backup, as it was set up: where to, with which key, and what of. Kept in the keychain, on this phone
/// only: a key copied to a new phone would send that phone's photos as this one's.
public struct BackupSetup: Codable, Equatable, Sendable {
    public var server: URL
    public var key: String
    public var phoneId: String
    /// The one switch: off, nothing is sent, and what has arrived stays where it is.
    public var isOn: Bool
    public var kinds: BackupKinds
    public var usesMobileData: Bool
    public var queue: BackupQueue
    /// How many files the open app sends at once, if someone chose (Settings › Backup › Advanced).
    public private(set) var chosenAtOnce: Int?

    /// The same of videos, for iOS with the app closed.
    public private(set) var chosenVideosWhenClosed: Int?

    public static let atOnceChoices = 1...10
    public static let atOnceAtFirst = 3
    public static let videosWhenClosedAtFirst = 2

    public var atOnce: Int {
        get { chosenAtOnce ?? Self.atOnceAtFirst }
        set { chosenAtOnce = Self.choice(newValue) }
    }

    /// iOS is given at least this many videos at a time, and more while they're short (`HandOverTurn`).
    public var videosWhenClosed: Int {
        get { chosenVideosWhenClosed ?? Self.videosWhenClosedAtFirst }
        set { chosenVideosWhenClosed = Self.choice(newValue) }
    }

    private static func choice(_ number: Int) -> Int {
        min(max(number, atOnceChoices.lowerBound), atOnceChoices.upperBound)
    }

    public init(server: URL, key: String, phoneId: String, isOn: Bool = true, kinds: BackupKinds = BackupKinds(),
                usesMobileData: Bool = false, queue: BackupQueue = BackupQueue()) {
        self.server = server
        self.key = key
        self.phoneId = phoneId
        self.isOn = isOn
        self.kinds = kinds
        self.usesMobileData = usesMobileData
        self.queue = queue
    }

    static let storeKey = "phone_backup"

    public static func load(from store: TokenStore) -> BackupSetup? {
        guard let text = try? store.read(key: storeKey) else { return nil }
        return try? JSONDecoder().decode(BackupSetup.self, from: Data(text.utf8))
    }

    /// Nothing only when there is none: a keychain that can't be read, as before the phone is first unlocked, throws.
    public static func read(from store: TokenStore) throws -> BackupSetup? {
        do {
            return try JSONDecoder().decode(BackupSetup.self, from: Data(try store.read(key: storeKey).utf8))
        } catch KeychainError.itemNotFound {
            return nil
        }
    }

    public func save(to store: TokenStore) throws {
        try store.save(key: Self.storeKey, value: String(decoding: JSONEncoder().encode(self), as: UTF8.self))
    }

    public static func remove(from store: TokenStore) throws {
        try store.delete(key: storeKey)
    }
}
