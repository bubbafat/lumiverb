import Foundation

/// A file's bytes between one that reads it at its own speed (Photos) and one that takes them piece by piece, as a
/// server far away does. The reader waits while `room` bytes lie here that nobody took: a long video is never in memory
/// whole, and nowhere a second time.
public final class PacedBytes: @unchecked Sendable {
    private let lock = NSCondition()
    private let room: Int
    private var held = Data()
    private var wanted: (count: Int, by: CheckedContinuation<Data, Error>)?
    private var over: Result<Void, Error>?

    public init(room: Int) { self.room = room }

    /// On the reader's own thread. Returns once all of `data` is here, or nobody wants any more of it.
    public func put(_ data: Data) {
        var rest = data[...]
        lock.lock()
        defer { lock.unlock() }
        while !rest.isEmpty {
            while over == nil, held.count >= most { lock.wait() }
            guard over == nil else { return }
            let some = rest.prefix(most - held.count)
            held.append(some)
            rest = rest.dropFirst(some.count)
            give()
        }
    }

    /// That was all of it, or there won't be more. What's said first counts.
    public func end(_ error: Error? = nil) {
        lock.lock()
        defer { lock.unlock() }
        guard over == nil else { return }
        over = error.map { .failure($0) } ?? .success(())
        give()
        lock.broadcast()
    }

    /// The next `count` bytes; fewer only at the end of the file.
    public func next(_ count: Int) async throws -> Data {
        try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { done in
                lock.lock()
                defer { lock.unlock() }
                wanted = (count, done)
                give()
                lock.broadcast()
            }
        } onCancel: {
            end(CancellationError())
        }
    }

    private var most: Int { max(room, wanted?.count ?? 0) }

    private func give() {
        guard let (count, done) = wanted else { return }
        if held.count < count {
            switch over {
            case nil: return
            case .failure(let error):
                wanted = nil
                return done.resume(throwing: error)
            case .success: break
            }
        }
        wanted = nil
        let some = Data(held.prefix(count))
        held = Data(held.dropFirst(count))
        done.resume(returning: some)
        lock.broadcast()
    }
}

/// A file that can only be read from its start, read from wherever the server is. For one task at a time.
public final class PacedFile: @unchecked Sendable {
    private let open: (PacedBytes) -> () -> Void
    private var bytes: PacedBytes?
    private var stop: (() -> Void)?
    /// How far it's read, and the piece before that: one cut short on its way is sent again.
    private var at = 0, last = Data()

    /// `open` begins to read the file into what it's given, and says how to stop that.
    public init(open: @escaping (PacedBytes) -> () -> Void) { self.open = open }

    /// Up to `count` bytes from `offset` on; none only at the end of the file.
    public func read(from offset: Int, upTo count: Int) async throws -> Data {
        if bytes == nil || offset < at - last.count {
            close()
            let new = PacedBytes(room: PieceSize.biggest)
            (bytes, stop) = (new, open(new))
        }
        if offset < at { return Data(last.suffix(at - offset).prefix(count)) }
        guard let bytes else { return Data() }
        while at < offset {
            let passed = try await bytes.next(min(offset - at, PieceSize.biggest)).count
            guard passed > 0 else { return Data() }
            (at, last) = (at + passed, Data())
        }
        last = try await bytes.next(count)
        at += last.count
        return last
    }

    public func close() {
        bytes?.end(CancellationError())
        stop?()
        (bytes, stop, at, last) = (nil, nil, 0, Data())
    }
}
