import CryptoKit
import Foundation

/// How the phone and the server say a file is the same: the SHA-256 of the SHA-256s of its 16 MiB blocks, the last
/// one shorter. The server's half is `src/server/phone_backup/hashes.py`; the two must agree to the byte.
public struct BlockHash: Sendable {
    public static let block = 16 * 1024 * 1024

    private var blocks = SHA256()
    private var current = SHA256()
    private var inBlock = 0
    /// The bytes hashed so far. A file's size is taken from here: Photos says 0 for one that came from iCloud.
    public private(set) var size = 0

    public init() {}

    public mutating func update(_ data: Data) {
        var rest = data[...]
        while !rest.isEmpty {
            let part = rest.prefix(Self.block - inBlock)
            current.update(data: part)
            inBlock += part.count
            size += part.count
            rest = rest.dropFirst(part.count)
            if inBlock == Self.block { endBlock() }
        }
    }

    /// The file ends here. As 64 lowercase hex digits.
    public mutating func finish() -> String {
        if inBlock > 0 { endBlock() }
        return blocks.finalize().map { String(format: "%02x", $0) }.joined()
    }

    private mutating func endBlock() {
        blocks.update(data: Data(current.finalize()))
        current = SHA256()
        inBlock = 0
    }
}
