import XCTest
@testable import LumiverbKit

/// Something that reads a file as Photos does: on its own thread, from the start, in chunks of its own size.
private final class Reader: @unchecked Sendable {
    let file: Data
    private let chunk: Int, breaksAt: Int?
    private let lock = NSLock()
    private var opens = 0, handed = 0, ends = 0

    var opened: Int { lock.withLock { opens } }
    /// Bytes it got rid of since it was last opened.
    var given: Int { lock.withLock { handed } }
    var ended: Int { lock.withLock { ends } }

    init(megabytes: Int, chunk: Int = 1_000_003, breaksAt: Int? = nil) {
        var made = Data(capacity: megabytes * 1_000_000)
        for n in 0..<(megabytes * 1_000_000 / 8) { withUnsafeBytes(of: UInt64(n) &* 0x9E37_79B9_7F4A_7C15) { made.append(contentsOf: $0) } }
        (file, self.chunk, self.breaksAt) = (made, chunk, breaksAt)
    }

    func open(_ bytes: PacedBytes) -> () -> Void {
        lock.withLock { (opens, handed) = (opens + 1, 0) }
        Thread { [self] in
            var at = 0
            while at < file.count {
                if let breaksAt, at >= breaksAt {
                    bytes.end(CocoaError(.fileReadUnknown))
                    break
                }
                let some = file[at..<min(at + chunk, file.count)]
                bytes.put(some)
                at += some.count
                lock.withLock { handed = at }
            }
            bytes.end()
            lock.withLock { ends += 1 }
        }.start()
        return {}
    }
}

final class PacedFileTests: XCTestCase {
    private func wait(_ what: String, until so: () -> Bool) async throws {
        for _ in 0..<500 where !so() { try await Task.sleep(for: .milliseconds(10)) }
        XCTAssertTrue(so(), what)
    }

    func testItsReadWholeAndInOrderInPiecesOfAnySize() async throws {
        let reader = Reader(megabytes: 30), file = PacedFile(open: reader.open)
        var all = Data(), sizes = [PieceSize.biggest, 64 * 1024, 300_001].makeIterator(), size = 1_500_000
        while true {
            let some = try await file.read(from: all.count, upTo: size)
            if some.isEmpty { break }
            all.append(some)
            size = sizes.next() ?? 2_000_000
        }
        XCTAssertEqual(all, reader.file)
        XCTAssertEqual(reader.opened, 1)
    }

    func testTheReaderWaitsForTheSlowerOne() async throws {
        let reader = Reader(megabytes: 60), file = PacedFile(open: reader.open)
        let piece = 1_000_000
        for n in 0..<3 {
            _ = try await file.read(from: n * piece, upTo: piece)
            try await Task.sleep(for: .milliseconds(100))
            XCTAssertLessThanOrEqual(reader.given, (n + 1) * piece + PieceSize.biggest)
        }
        file.close()
    }

    func testAPhotosReaderThatHandsOverAllOfItAtOnceWaitsToo() async throws {
        let reader = Reader(megabytes: 20, chunk: 20_000_000), file = PacedFile(open: reader.open)
        let some = try await file.read(from: 0, upTo: 100)
        XCTAssertEqual(some, reader.file.prefix(100))
        try await Task.sleep(for: .milliseconds(50))
        XCTAssertEqual(reader.given, 0)
        let rest = try await file.read(from: 100, upTo: 20_000_000)
        XCTAssertEqual(rest, reader.file.dropFirst(100))
    }

    func testItGoesOnWhereTheServerIs() async throws {
        let reader = Reader(megabytes: 30), file = PacedFile(open: reader.open)
        let some = try await file.read(from: 21_000_007, upTo: 5_000)
        XCTAssertEqual(some, reader.file[21_000_007..<21_005_007])
    }

    func testAPieceCutShortIsSentAgainWithoutReadingAgain() async throws {
        let reader = Reader(megabytes: 30), file = PacedFile(open: reader.open)
        _ = try await file.read(from: 0, upTo: 4_000_000)
        _ = try await file.read(from: 4_000_000, upTo: 4_000_000)
        var at = 4_000_000
        while at < 9_000_000 {
            let some = try await file.read(from: at, upTo: 300_000)
            XCTAssertEqual(some, reader.file[at..<(at + some.count)])
            at += some.count
        }
        XCTAssertEqual(reader.opened, 1)
    }

    func testFurtherBackItBeginsAgain() async throws {
        let reader = Reader(megabytes: 30), file = PacedFile(open: reader.open)
        _ = try await file.read(from: 10_000_000, upTo: 1_000_000)
        let some = try await file.read(from: 2_000_000, upTo: 1_000_000)
        XCTAssertEqual(some, reader.file[2_000_000..<3_000_000])
        XCTAssertEqual(reader.opened, 2)
        try await wait("the first reader is let go") { reader.ended >= 1 }
    }

    func testAReaderThatFailsSaysSo() async throws {
        let reader = Reader(megabytes: 30, breaksAt: 5_000_000), file = PacedFile(open: reader.open)
        do {
            _ = try await file.read(from: 20_000_000, upTo: 1_000)
            XCTFail("there is nothing there")
        } catch {
            XCTAssertTrue(error is CocoaError)
        }
    }

    func testClosedOrCancelledTheReaderIsLetGo() async throws {
        let reader = Reader(megabytes: 60), file = PacedFile(open: reader.open)
        _ = try await file.read(from: 0, upTo: 1_000)
        file.close()
        try await wait("closed") { reader.ended == 1 }

        let quiet = PacedFile { _ in {} } // one that never says anything
        let task = Task { try await quiet.read(from: 0, upTo: 10) }
        try await Task.sleep(for: .milliseconds(50))
        task.cancel()
        let how = await task.result
        XCTAssertThrowsError(try how.get()) { XCTAssertTrue($0 is CancellationError) }
    }
}
