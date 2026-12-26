import Foundation

/// The dates a search panel offers, as `BrowseFilter`'s first and last day.
public enum DateChoice: String, CaseIterable, Identifiable, Sendable {
    case today = "Today"
    case thisWeek = "This week"
    case thisMonth = "This month"
    case thisYear = "This year"
    case lastYear = "Last year"

    public var id: String { rawValue }

    /// Its first and last day. A clip's day is its camera's (`takenAtText`),
    /// and today is this phone's: the same for photos taken where it is.
    public func days(now: Date = Date(), calendar: Calendar = .current) -> (from: String, to: String) {
        let unit: Calendar.Component
        switch self {
        case .today: unit = .day
        case .thisWeek: unit = .weekOfYear
        case .thisMonth: unit = .month
        case .thisYear, .lastYear: unit = .year
        }
        let start = calendar.dateInterval(of: unit, for: now)?.start ?? now
        if self == .lastYear {
            let from = calendar.date(byAdding: .year, value: -1, to: start) ?? start
            let to = calendar.date(byAdding: .day, value: -1, to: start) ?? start
            return (Self.day(from, calendar), Self.day(to, calendar))
        }
        return (Self.day(start, calendar), Self.day(now, calendar))
    }

    /// YYYY-MM-DD in this calendar.
    public static func day(_ date: Date, _ calendar: Calendar = .current) -> String {
        let format = DateFormatter()
        format.calendar = Calendar(identifier: .gregorian)
        format.locale = Locale(identifier: "en_US_POSIX")
        format.timeZone = calendar.timeZone
        format.dateFormat = "yyyy-MM-dd"
        return format.string(from: date)
    }

    /// The day YYYY-MM-DD says, at its start; nil when it isn't one.
    public static func date(_ day: String, _ calendar: Calendar = .current) -> Date? {
        let format = DateFormatter()
        format.calendar = Calendar(identifier: .gregorian)
        format.locale = Locale(identifier: "en_US_POSIX")
        format.timeZone = calendar.timeZone
        format.dateFormat = "yyyy-MM-dd"
        return format.date(from: day)
    }
}

public extension BrowseFilter {
    /// The dates it's limited to, as a person says them: "Jun 1 – 4, 2024".
    /// Nil when it isn't.
    var datesSaid: String? {
        guard let first = dateFrom ?? dateTo, let last = dateTo ?? dateFrom,
              let from = DateChoice.date(first), let to = DateChoice.date(last) else { return nil }
        let format = DateIntervalFormatter()
        format.dateStyle = .medium
        format.timeStyle = .none
        return format.string(from: from, to: to)
    }
}
