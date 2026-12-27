import Foundation
import os.log

private let logger = Logger(subsystem: "io.lumiverb.app", category: "Readable")

/// A list as far as this app can read it. A server newer than the app may hold something it can't: that one is left
/// out (and logged), not the whole page with it. When it can read none of them, the list fails as it would have:
/// "nothing here" would be wrong.
///
/// For what's browsed. Never for what's about to be deleted or changed, where one left out has to be said
/// (`ProjectUsage`).
@propertyWrapper
public struct Readable<Element: Decodable>: Decodable {
    public var wrappedValue: [Element]

    public init(wrappedValue: [Element]) {
        self.wrappedValue = wrappedValue
    }

    /// One of the list, or why it can't be read. Never throws, so the list goes on to the next.
    private struct Tried: Decodable {
        let result: Result<Element, Error>

        init(from decoder: Decoder) {
            result = Result { try Element(from: decoder) }
        }
    }

    public init(from decoder: Decoder) throws {
        let tried = try [Tried](from: decoder).map(\.result)
        let read = tried.compactMap { try? $0.get() }
        wrappedValue = read
        guard read.count < tried.count else { return }
        if read.isEmpty { _ = try tried[0].get() }
        logger.error("\(tried.count - read.count, privacy: .public) of \(tried.count, privacy: .public) \(String(describing: Element.self), privacy: .public) can't be read by this app")
    }
}

extension Readable: Encodable where Element: Encodable {
    public func encode(to encoder: Encoder) throws {
        try wrappedValue.encode(to: encoder)
    }
}

extension Readable: Equatable where Element: Equatable {}
extension Readable: Sendable where Element: Sendable {}
