import Foundation

/// What was taken around this day of the year, in one earlier year.
public struct YearAround: Decodable, Identifiable, Hashable, Sendable {
    public let year: Int
    /// The first and last day any of it was taken (YYYY-MM-DD).
    public let dateFrom: String
    public let dateTo: String
    public let count: Int
    /// How many of them are videos.
    public let videos: Int
    public let coverAssetId: String

    public var id: Int { year }

    /// "2019"; "2019 – 2020" when it goes on past New Year; "Jan 2020" with
    /// nothing before it, as the next year's card may say 2020.
    public var name: String {
        let (first, last) = (dateFrom.prefix(4), dateTo.prefix(4))
        if first != last { return "\(first) – \(last)" }
        guard Int(first) != year, let day = DateChoice.date(dateFrom) else { return String(first) }
        return day.formatted(.dateTime.month(.abbreviated).year())
    }

    /// "38 photos", "1 video", "38 photos and videos".
    public var said: String {
        if videos == 0 { return "\(count.formatted()) \(count == 1 ? "photo" : "photos")" }
        if videos == count { return "\(count.formatted()) \(count == 1 ? "video" : "videos")" }
        return "\(count.formatted()) photos and videos"
    }

    /// Its days, to list them by.
    public var filter: BrowseFilter {
        var filter = BrowseFilter()
        filter.dateFrom = dateFrom
        filter.dateTo = dateTo
        return filter
    }
}

extension APIClient {
    private struct Around: Decodable { let years: [YearAround] }

    /// `GET /v1/query/around`: the earlier years with something around this day
    /// (YYYY-MM-DD, this phone's), the latest first. In these libraries, or
    /// (nil) every one the person sees.
    public func yearsAround(_ day: String, in libraries: [String]?) async throws -> [YearAround] {
        let found: Around = try await get("/v1/query/around", queryItems: [
            URLQueryItem(name: "day", value: day),
        ] + (libraries ?? []).map { URLQueryItem(name: "library_id", value: $0) })
        return found.years
    }
}
