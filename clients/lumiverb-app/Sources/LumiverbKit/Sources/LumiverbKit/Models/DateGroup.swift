import Foundation

/// A group of assets sharing the same calendar date, used to render
/// date-separated sections in the browse grid.
public struct DateGroup: Sendable, Equatable {
    /// Human-readable date label, e.g. "Tuesday, June 4, 2024" or "Unknown date".
    public let label: String
    /// ISO date string (YYYY-MM-DD) or nil for the "Unknown date" group.
    public let dateISO: String?
    /// Assets in this group, in their original order.
    public let assets: [AssetPageItem]

    public init(label: String, dateISO: String?, assets: [AssetPageItem]) {
        self.label = label
        self.dateISO = dateISO
        self.assets = assets
    }
}

// MARK: - Grouping

/// ISO8601 parsers (reused across calls). Thread-safe: DateFormatter and
/// ISO8601DateFormatter are documented as safe for concurrent reads once
/// fully configured. The `nonisolated(unsafe)` silences the static-storage
/// check without changing runtime behavior.
nonisolated(unsafe) private let iso8601WithFrac: ISO8601DateFormatter = {
    let f = ISO8601DateFormatter()
    f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    return f
}()
nonisolated(unsafe) private let iso8601NoFrac: ISO8601DateFormatter = {
    let f = ISO8601DateFormatter()
    f.formatOptions = [.withInternetDateTime]
    return f
}()

private func parseISO8601(_ string: String) -> Date? {
    iso8601WithFrac.date(from: string) ?? iso8601NoFrac.date(from: string)
}

/// How long ago something happened on the server ("2 hours ago"); nil when
/// `iso` isn't a time.
public func timeAgo(_ iso: String, now: Date = Date()) -> String? {
    guard let then = parseISO8601(iso) else { return nil }
    let f = RelativeDateTimeFormatter()
    f.dateTimeStyle = .named
    return f.localizedString(for: min(then, now), relativeTo: now)
}

/// `taken_at` is the camera's own clock, kept by the server as if it were UTC
/// (ADR-017). Read back as UTC, a clip's time and day are the same for
/// everyone, wherever their phone or Mac is.
private let cameraClock = TimeZone(identifier: "UTC")!

/// When a clip was added to its library, written as `taken_at` is: a clock's
/// own time as if it were UTC, here this device's. `created_at` is a moment,
/// so the day it falls on depends on where it is read; written this way,
/// what reads a camera's clock (`dayKey`, `takenAtText`) reads it too. Nil
/// when `iso` isn't a time.
public func addedInOwnClock(_ iso: String, zone: TimeZone = .current) -> String? {
    guard let added = parseISO8601(iso) else { return nil }
    return iso8601NoFrac.string(from: added.addingTimeInterval(TimeInterval(zone.secondsFromGMT(for: added))))
}

/// When a clip was taken, in the camera's own clock; nil when `iso` isn't a date.
public func takenAtText(_ iso: String, date: DateFormatter.Style, time: DateFormatter.Style) -> String? {
    guard let taken = parseISO8601(iso) else { return nil }
    let f = DateFormatter()
    f.dateStyle = date
    f.timeStyle = time
    f.timeZone = cameraClock
    return f.string(from: taken)
}

/// Label formatter: "Tuesday, June 4, 2024"
private let labelFormatter: DateFormatter = {
    let f = DateFormatter()
    f.dateFormat = "EEEE, MMMM d, yyyy"
    f.locale = Locale(identifier: "en_US")
    f.timeZone = cameraClock
    return f
}()

/// ISO date formatter: "2024-06-04"
private let isoDateFormatter: DateFormatter = {
    let f = DateFormatter()
    f.dateFormat = "yyyy-MM-dd"
    f.locale = Locale(identifier: "en_US_POSIX")
    f.timeZone = cameraClock
    return f
}()

/// Generic date bucket for any item type. Used by `DateGroupedGrid` so
/// all four iOS grids (Photos / Collections / People / Favorites) can
/// share the same date-grouping logic regardless of their item shape.
public struct DateBucket<Item>: Identifiable {
    /// YYYY-MM-DD; nil for those with no date.
    public let dateISO: String?
    public let items: [Item]
    public let assetIds: [String]  // for select-all-in-date

    public var id: String { dateISO ?? "" }

    /// "Tuesday, June 4, 2024". Worked out when it's asked for: a long list has
    /// thousands of days, and few on screen.
    public var label: String {
        dateISO.flatMap(isoDateFormatter.date).map(labelFormatter.string) ?? "Unknown date"
    }
}

/// The ids in the order a grid grouped by date shows them, for next and
/// previous to follow what's on screen (a project's clips come in its own
/// order).
public func idsAsShownByDate<Item>(
    _ items: [Item],
    dateString: (Item) -> String?,
    assetId: (Item) -> String
) -> [String] {
    bucketByDate(items, dateString: dateString, assetId: assetId).flatMap(\.assetIds)
}

/// The day `iso` says, in the camera's own clock (YYYY-MM-DD); nil when it isn't a date.
func dayKey(_ iso: String) -> String? {
    // As the server writes it: read letter by letter, since a grid may ask for every clip of a library.
    if iso.hasSuffix("+00:00") || iso.hasSuffix("Z") {
        let day = iso.utf8.prefix(11)
        let isDay = day.count == 11 && day.enumerated().allSatisfy { at, letter in
            switch at {
            case 4, 7: letter == UInt8(ascii: "-")
            case 10: letter == UInt8(ascii: "T")
            default: (UInt8(ascii: "0")...UInt8(ascii: "9")).contains(letter)
            }
        }
        if isDay { return String(iso.prefix(10)) }
    }
    return parseISO8601(iso).map(isoDateFormatter.string)
}

/// The items by the day `dateString` says, the latest day first, each day's in the order they came. Those with
/// no date come last, under "Unknown date". For any item a grid shows (`DateGroupedGrid`).
public func bucketByDate<Item>(
    _ items: [Item],
    dateString: (Item) -> String?,
    assetId: (Item) -> String
) -> [DateBucket<Item>] {
    var days: [String?: [Item]] = [:]
    for item in items {
        days[dateString(item).flatMap(dayKey), default: []].append(item)
    }
    return days.sorted { ($0.key ?? "") > ($1.key ?? "") }.map { day, items in
        DateBucket(dateISO: day, items: items, assetIds: items.map(assetId))
    }
}

/// Clips by the day they were taken, the latest first; those with no date come last, as the server lists them.
public func groupAssetsByDate(_ assets: [AssetPageItem]) -> [DateGroup] {
    bucketByDate(assets, dateString: \.takenAt, assetId: \.assetId).map {
        DateGroup(label: $0.label, dateISO: $0.dateISO, assets: $0.items)
    }
}
