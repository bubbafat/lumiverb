import Combine
import LumiverbKit
import Network
import Photos
import SwiftUI

/// This phone's backup: what's on the phone, what the server has of it, and the sending while the app is open.
/// It outlives a session: a session ends after days, and photos are still to be backed up.
@MainActor
final class BackupState: NSObject, ObservableObject {
    struct Row: Identifiable, Equatable {
        let item: BackupItem
        let status: BackupStatus
        var id: String { item.id }
    }

    /// Why nothing is being sent now.
    enum Trouble: Equatable {
        case noPhotoAccess
        case waitingForWiFi
        case unreachable
        case setUpAgain
        /// The server's own words: its drive isn't connected, say.
        case server(String)
    }

    static let atOnce = 3
    /// How many waiting ones the list shows: a first backup has tens of thousands.
    static let mostShown = 100

    @Published private(set) var setup: BackupSetup?
    @Published private(set) var libraryName: String?
    @Published private(set) var trouble: Trouble?
    /// Until the phone and the server have been compared once.
    @Published private(set) var isLooking = false
    /// Photos and videos that are to be backed up, and those the server calls safe.
    @Published private(set) var wanted = 0
    @Published private(set) var safe = 0
    @Published private(set) var photosLeft = 0
    @Published private(set) var videosLeft = 0
    /// Those that aren't safe: being sent, failed, paused, then waiting.
    @Published private(set) var rows: [Row] = []
    @Published private(set) var skipped: [Row] = []

    private let store = KeychainHelper(thisDeviceOnly: true)
    private var client: PhoneBackupClient?
    private var session: URLSession?
    private var isOpen = false
    private var items: [String: BackupItem] = [:]
    private var line: [BackupItem] = []
    private var safeIds: Set<String> = []
    /// All there, and being read back from the server's disk.
    private var checking: Set<String> = []
    private var shares: [String: Double] = [:]
    private var parts: [String: [BackupPart]] = [:]
    private var tries: [String: Int] = [:]
    private var going: [String: (mark: UUID, task: Task<Void, Never>)] = [:]
    private var looking: Task<Void, Never>?
    private var again: Task<Void, Never>?
    private let network = NWPathMonitor()
    private var isExpensive = false

    override init() {
        setup = BackupSetup.load(from: KeychainHelper(thisDeviceOnly: true))
        super.init()
        network.pathUpdateHandler = { [weak self] path in
            let expensive = path.isExpensive
            Task { @MainActor in self?.networkChanged(isExpensive: expensive) }
        }
        network.start(queue: DispatchQueue(label: "io.lumiverb.app.backup.network"))
    }

    var isSending: Bool { !going.isEmpty }

    // MARK: - Setting it up

    /// Whether this iPhone can be set up with the server now; throws why not.
    func checkSetUp(with app: iOSAppState) async throws {
        guard let client = app.client else { throw APIError.noToken }
        try await PhoneSetUp.check(client)
    }

    func setUp(with app: iOSAppState, name: String, password: String?) async throws {
        guard let client = app.client else { throw APIError.noToken }
        let made = try await PhoneSetUp.setUp(client, name: name, password: password)
        try made.save(to: store)
        setup = made
        _ = await PHPhotoLibrary.requestAuthorization(for: .readWrite)
        open()
    }

    /// Signed out, or removed here: the key goes from this phone, and from the server when it answers. What arrived
    /// there stays.
    func remove(with app: iOSAppState) async {
        guard let old = setup else { return }
        close()
        try? BackupSetup.remove(from: store)
        setup = nil
        (items, line, safeIds, checking, shares, parts) = ([:], [], [], [], [:], [:])
        count()
        if let client = app.client { try? await PhoneSetUp.remove(old.phoneId, client) }
    }

    func change(_ how: (inout BackupSetup) -> Void) {
        guard var new = setup else { return }
        how(&new)
        guard new != setup else { return }
        setup = new
        try? new.save(to: store)
        close(staysOpen: true)
        open()
    }

    // MARK: - The app opens and closes

    func open() {
        isOpen = true
        guard let setup, setup.isOn else {
            trouble = nil
            count()
            return
        }
        if client == nil {
            let configuration = URLSessionConfiguration.ephemeral
            configuration.allowsExpensiveNetworkAccess = setup.usesMobileData
            configuration.timeoutIntervalForRequest = 60
            configuration.waitsForConnectivity = false
            let session = URLSession(configuration: configuration)
            self.session = session
            client = PhoneBackupClient(server: setup.server, key: setup.key, session: session)
            PhonePhotos.removeCopies()
            PHPhotoLibrary.shared().register(self)
        }
        look()
    }

    /// The app is leaving the screen, or the switch went off: what the server has of each file stays there.
    func close(staysOpen: Bool = false) {
        isOpen = staysOpen
        looking?.cancel()
        again?.cancel()
        for (_, task) in going.values { task.cancel() }
        going = [:]
        PHPhotoLibrary.shared().unregisterChangeObserver(self)
        session?.invalidateAndCancel()
        (session, client, looking, again) = (nil, nil, nil, nil)
        isLooking = false
        count()
    }

    private func networkChanged(isExpensive: Bool) {
        self.isExpensive = isExpensive
        guard isOpen, client != nil, let setup, !setup.usesMobileData else { return }
        if isExpensive {
            stop(.waitingForWiFi)
        } else if trouble == .waitingForWiFi || trouble == .unreachable {
            look()
        }
    }

    // MARK: - Comparing the phone with the server

    private func look() {
        guard let client, let setup else { return }
        guard PHPhotoLibrary.authorizationStatus(for: .readWrite) == .authorized else { return stop(.noPhotoAccess) }
        guard setup.usesMobileData || !isExpensive else { return stop(.waitingForWiFi) }
        looking?.cancel()
        again?.cancel()
        if items.isEmpty { isLooking = true }
        let had = parts, kinds = setup.kinds
        looking = Task {
            do {
                let here = try await client.here()
                let found = await Task.detached { PhonePhotos.items().filter { kinds.takes($0.kind) } }.value
                let known = Dictionary(grouping: try await client.known(found.map(\.id)), by: \.photo)
                let begun = found.map(\.id).filter { known[$0] != nil && had[$0] == nil }
                let read = await Task.detached { PhonePhotos.parts(of: begun) }.value
                try Task.checkCancellation()
                libraryName = here.libraryName
                parts.merge(read) { $1 }
                items = Dictionary(found.map { ($0.id, $0) }, uniquingKeysWith: { $1 })
                (safeIds, checking) = ([], [])
                for item in found {
                    guard let files = known[item.id] else { continue }
                    learn(item, files, kinds)
                }
                (trouble, isLooking) = (nil, false)
                guard here.on else { return stop(.server("Backup is off on this server.")) }
                arrange()
                // One the server is still reading back, or a photo taken meanwhile.
                lookAgain(after: checking.isEmpty ? 300 : 20)
            } catch is CancellationError {
            } catch {
                if !Task.isCancelled { failed(with: error as? BackupProblem ?? .unreachable) }
            }
        }
    }

    private func learn(_ item: BackupItem, _ files: [SentFile], _ kinds: BackupKinds) {
        // Apple's list of edits isn't waited for.
        let needed = kinds.parts(parts[item.id] ?? [], of: item.kind).filter { $0 != .adjustments }
        let there = needed.map { part in files.first { $0.file == part.rawValue } }
        if !needed.isEmpty, there.allSatisfy({ $0?.safe == true }) {
            safeIds.insert(item.id)
        } else if !needed.isEmpty, there.allSatisfy({ $0?.safe == true || $0?.state == .checking }) {
            checking.insert(item.id)
            shares[item.id] = 1
        } else {
            let (has, size) = files.reduce((0, 0)) { ($0.0 + $1.received, $0.1 + $1.size) }
            shares[item.id] = size > 0 ? min(Double(has) / Double(size), 0.99) : 0
        }
    }

    private func lookAgain(after seconds: Double) {
        again?.cancel()
        again = Task {
            try? await Task.sleep(for: .seconds(seconds))
            if !Task.isCancelled { look() }
        }
    }

    // MARK: - Sending

    /// The line is made again: after a press, or once the phone and the server were compared.
    private func arrange() {
        guard let setup else { return }
        // Without the ones on their way: they have their own place at the top of the list.
        line = setup.queue.next(Array(items.values), safe: safeIds.union(checking).union(going.keys))
        fill()
    }

    private func fill() {
        guard isOpen, trouble == nil, let client, let setup, setup.isOn else { return count() }
        let sender = BackupSender(client: client, kinds: setup.kinds, usesMobileData: setup.usesMobileData)
        while going.count < Self.atOnce {
            // One video at a time: two long ones side by side only make both late.
            let hasVideo = going.keys.contains { items[$0]?.isVideo == true }
            guard let next = line.firstIndex(where: { going[$0.id] == nil && !($0.isVideo && hasVideo) }) else { break }
            start(line.remove(at: next), sender)
        }
        count()
    }

    private func start(_ item: BackupItem, _ sender: BackupSender) {
        let mark = UUID()
        let progress: @Sendable (Int, Int) -> Void = { [weak self] has, size in
            Task { @MainActor in self?.moved(item.id, mark, has, size) }
        }
        let task = Task { [weak self] in
            let ended: Result<Bool, Error>
            do {
                ended = .success(try await sender.send(item, progress: progress))
            } catch {
                ended = .failure(error)
            }
            self?.ended(item, mark, ended)
        }
        going[item.id] = (mark, task)
    }

    private func moved(_ id: String, _ mark: UUID, _ has: Int, _ size: Int) {
        guard going[id]?.mark == mark, size > 0 else { return }
        shares[id] = Double(has) / Double(size)
        show()
    }

    private func ended(_ item: BackupItem, _ mark: UUID, _ how: Result<Bool, Error>) {
        // Paused or closed meanwhile, or begun again since.
        guard going[item.id]?.mark == mark else { return }
        going[item.id] = nil
        switch how {
        case .success(true):
            safeIds.insert(item.id)
            tries[item.id] = nil
            keep { $0.forget(item.id) }
        case .success(false):
            checking.insert(item.id)
            lookAgain(after: 20)
        case .failure(let error):
            if let problem = error as? BackupProblem {
                if case .refused(let why) = problem {
                    keep { $0.fail(item.id, why) }
                } else {
                    line.insert(item, at: 0)
                    return failed(with: problem)
                }
            } else {
                // Photos couldn't give it: iCloud didn't answer, or this phone is full.
                tries[item.id, default: 0] += 1
                if tries[item.id, default: 0] < 3 {
                    line.append(item)
                } else {
                    tries[item.id] = nil
                    keep { $0.fail(item.id, "Photos couldn't open it.") }
                }
            }
        }
        fill()
    }

    private func failed(with problem: BackupProblem) {
        switch problem {
        case .unreachable: stop(.unreachable, trying: 15)
        case .notNow(let why): stop(.server(why), trying: 60)
        case .setUpAgain: stop(.setUpAgain)
        case .askAgain, .refused: lookAgain(after: 5)
        }
    }

    private func stop(_ why: Trouble, trying seconds: Double? = nil) {
        looking?.cancel()
        for (_, task) in going.values { task.cancel() }
        going = [:]
        (trouble, isLooking) = (why, false)
        count()
        if let seconds { lookAgain(after: seconds) } else { again?.cancel() }
    }

    // MARK: - What the person presses

    func press(_ press: BackupStatus.Press, on id: String) {
        if press == .pause { stopSending(id) }
        keep { $0.press(press, on: id) }
        arrange()
    }

    func skip(_ id: String) {
        stopSending(id)
        keep { $0.skip(id) }
        arrange()
    }

    private func stopSending(_ id: String) {
        going[id]?.task.cancel()
        going[id] = nil
    }

    private func keep(_ change: (inout BackupQueue) -> Void) {
        guard var new = setup else { return }
        change(&new.queue)
        guard new != setup else { return }
        setup = new
        try? new.save(to: store)
    }

    // MARK: - What the screen shows

    private func count() {
        let queue = setup?.queue ?? BackupQueue()
        let counted = items.values.filter { !queue.skipped.contains($0.id) }
        let left = counted.filter { !safeIds.contains($0.id) }
        wanted = counted.count
        safe = counted.count - left.count
        videosLeft = left.count(where: \.isVideo)
        photosLeft = left.count - videosLeft
        show()
    }

    private func show() {
        let queue = setup?.queue ?? BackupQueue()
        func row(_ item: BackupItem) -> Row {
            Row(item: item, status: checking.contains(item.id) ? .working(1) : queue.status(
                of: item.id, safe: safeIds.contains(item.id), share: shares[item.id] ?? 0, sending: going[item.id] != nil))
        }
        func some(_ ids: some Sequence<String>) -> [BackupItem] {
            ids.compactMap { items[$0] }.sorted { ($0.takenAt ?? .distantPast, $0.id) > ($1.takenAt ?? .distantPast, $1.id) }
        }
        rows = (some(going.keys) + some(checking) + some(queue.failed.keys) + some(queue.paused)
            + line.prefix(Self.mostShown)).map(row)
        skipped = some(queue.skipped).map(row)
    }
}

extension BackupState: PHPhotoLibraryChangeObserver {
    /// Taken, deleted or edited: looked at again once it's been quiet a moment.
    nonisolated func photoLibraryDidChange(_ change: PHChange) {
        Task { @MainActor in
            if self.isOpen, self.client != nil, self.trouble == nil { self.lookAgain(after: 3) }
        }
    }
}
