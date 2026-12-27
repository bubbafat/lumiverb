import Foundation

/// How much of a grid's list has come: a day's count is shown only once all of
/// the day has.
public enum DaysListed: Sendable {
    case all
    /// More may come; the list is by day and ends in this one (YYYY-MM-DD), or
    /// ("") among those with no date.
    case upTo(String)
    /// More may come, to any day: the list has another order.
    case some

    public func isWhole(_ day: String?) -> Bool {
        switch self {
        case .all: true
        case .upTo(let last): (day ?? "") != last
        case .some: false
        }
    }

    var isAll: Bool { if case .all = self { true } else { false } }
}
