import Foundation

/// Where each day of a list sits on the edge that its handle moves along, from
/// 0 (the latest) to 1. Half of the edge goes by how many clips a day has, half
/// is shared between the months that have any: by the count alone, ten quiet
/// years beside one busy month would have no room for a finger.
public struct DaysRail: Equatable, Sendable {
    public struct Day: Decodable, Equatable, Sendable {
        public let day: String
        public let count: Int
    }

    /// A day, and how much of it (0 to 1) comes before.
    public struct Point: Equatable, Sendable {
        public var day: String
        public var part: Double = 0
    }

    /// The latest first.
    private let days: [String]
    /// Where each day begins, and the end.
    private let edges: [Double]
    /// Where each month's latest day begins: its place in `days`.
    private let months: [Int]

    /// Nil when there's nothing to jump between: all of it is in one month.
    /// `days` come the latest first.
    public init?(_ days: [Day]) {
        let days = days.filter { $0.count > 0 }
        let months = days.indices.filter { $0 == 0 || days[$0].day.prefix(7) != days[$0 - 1].day.prefix(7) }
        guard months.count > 1 else { return nil }
        let all = Double(days.reduce(0) { $0 + $1.count })
        var edges = [0.0]
        for (at, first) in months.enumerated() {
            let ofMonth = days[first..<(at + 1 < months.count ? months[at + 1] : days.count)]
            let itsClips = Double(ofMonth.reduce(0) { $0 + $1.count })
            for day in ofMonth {
                let byCount = Double(day.count) / all
                let byMonth = Double(day.count) / itsClips / Double(months.count)
                edges.append(edges[edges.count - 1] + (byCount + byMonth) / 2)
            }
        }
        edges[edges.count - 1] = 1 // whatever the sums rounded to
        self.days = days.map(\.day)
        self.edges = edges
        self.months = months
    }

    /// Where a point is. A day the rail doesn't have (added since) is where the
    /// day before it begins.
    public func place(of point: Point) -> Double {
        let at = days.bound { $0 <= point.day }
        guard at < days.count else { return 1 }
        guard days[at] == point.day else { return edges[at] }
        return edges[at] + (edges[at + 1] - edges[at]) * min(max(point.part, 0), 1)
    }

    /// What's at a place.
    public func point(at place: Double) -> Point {
        let at = max(edges.bound { $0 > place } - 1, 0)
        guard at < days.count else { return Point(day: days[days.count - 1], part: 1) }
        return Point(day: days[at], part: min(max((place - edges[at]) / (edges[at + 1] - edges[at]), 0), 1))
    }

    /// The latest day of the next month before the one a day is in, or after it;
    /// nil when there's none.
    public func month(after day: String, by step: Int) -> String? {
        let month = day.prefix(7)
        let next = step > 0
            ? months.first { days[$0].prefix(7) < month }
            : months.last { days[$0].prefix(7) > month }
        return next.map { days[$0] }
    }

    /// Each year, and where its latest day begins.
    public var years: [(year: String, place: Double)] {
        months.filter { $0 == 0 || days[$0].prefix(4) != days[$0 - 1].prefix(4) }
            .map { (String(days[$0].prefix(4)), edges[$0]) }
    }
}

private extension Array {
    /// The first index from which `isPast` holds, when it holds for all after
    /// the first it holds for.
    func bound(where isPast: (Element) -> Bool) -> Int {
        var (low, high) = (0, count)
        while low < high {
            let middle = (low + high) / 2
            if isPast(self[middle]) { high = middle } else { low = middle + 1 }
        }
        return low
    }
}

/// "Jan 19, 2025": a day (YYYY-MM-DD) as the handle says it.
func shortDay(_ day: String, style: Date.FormatStyle.DateStyle = .abbreviated) -> String {
    var format = Date.FormatStyle(date: style, time: .omitted)
    format.timeZone = .gmt
    guard let date = try? Date(day + "T00:00:00Z", strategy: .iso8601) else { return day }
    return date.formatted(format)
}
