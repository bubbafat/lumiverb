import Foundation

/// Pausing the server's processing from an app: until someone resumes it, or for a while (Robert,
/// Dec 21: "There is full, permanent, pause and timed pause. Kind of like Google Drive."). How long
/// is always one number, never a flag beside it or a missing value: minutes when pausing, seconds
/// when read (`ends_in`). Pausing again takes the latest choice; Resume is how not to wait.
public enum ProcessingPause {
    /// Until someone resumes it: 2³¹−1, the same in every language's int (`FOREVER` on the
    /// server). Taken at its word it's still forever: about 4,000 years of minutes, 68 of seconds
    /// (Robert: "even if we're wrong we're right").
    public static let forever = 2_147_483_647
    /// The longest pause for a while the server takes: a week, in minutes.
    public static let mostMinutes = 7 * 24 * 60
    /// How long the menu's main item pauses for (the plan: "I need you to pause for 2 hours").
    public static let usualMinutes = 120

    /// Whether this user may pause the server's processing: an admin, not trying the demo (the
    /// server refuses anyone else; the menu doesn't offer it).
    public static func canPause(_ user: CurrentUser?) -> Bool {
        guard let user else { return false }
        return user.role == "admin" && !user.demo
    }

    /// What the menu calls the server's computer: its address's host, without scheme or port,
    /// or "this Mac" for one on this Mac (`SavedServers.label` would say "http://localhost:8080").
    public static func computerName(serverURL: String) -> String {
        guard let host = URLComponents(string: serverURL)?.host, !host.isEmpty else {
            return "the server"
        }
        let bare = host.trimmingCharacters(in: CharacterSet(charactersIn: "[]")).lowercased()
        return ["localhost", "127.0.0.1", "::1"].contains(bare) ? "this Mac" : host
    }

    /// One way to pause, as the "Pause…" menu offers it.
    public struct Choice: Equatable, Sendable {
        public let label: String
        /// How long, as of when the choices were made.
        public let minutes: Int
        /// For a choice of a moment ("Until 8 AM"): that moment, so a click later still means it.
        public let until: Date?

        public init(label: String, minutes: Int, until: Date? = nil) {
            self.label = label
            self.minutes = minutes
            self.until = until
        }

        /// How long, when it's clicked at `now`: the minutes left to its moment (nil once that has
        /// passed: the menu was open across it, and the next one is a day off), else `minutes`.
        public func minutes(at now: Date) -> Int? {
            guard let until else { return minutes }
            let left = Int((until.timeIntervalSince(now) / 60).rounded(.up))
            return (1...ProcessingPause.mostMinutes).contains(left) ? left : nil
        }
    }

    /// The "Pause…" menu: an hour, two, until 8 in the morning by this Mac's clock, or until
    /// someone resumes it.
    public static func choices(
        now: Date = Date(), calendar: Calendar = .current, locale: Locale = .current
    ) -> [Choice] {
        var choices = [Choice(label: "1 hour", minutes: 60), Choice(label: "2 hours", minutes: 120)]
        if let morning = calendar.nextDate(
            after: now, matching: DateComponents(hour: 8, minute: 0, second: 0),
            matchingPolicy: .nextTime
        ) {
            let minutes = Int((morning.timeIntervalSince(now) / 60).rounded(.up))
            if (1...mostMinutes).contains(minutes) {
                let at = format(morning, template: "j", calendar: calendar, locale: locale)
                let day = calendar.isDate(morning, inSameDayAs: now) ? "" : " tomorrow"
                choices.append(Choice(label: "Until \(at)\(day)", minutes: minutes, until: morning))
            }
        }
        choices.append(Choice(label: "Until I resume", minutes: forever))
        return choices
    }

    /// When a pause ends, by this Mac's clock and in its own time zone: a pause ends at a moment.
    /// That's the opposite of a photo's time, which is shown as its camera's clock said it, so
    /// don't copy this for those. As the web app says it (`pauseEnds`): the time today, the
    /// weekday too within 6 days, the date beyond.
    public static func when(
        _ end: Date, now: Date = Date(), calendar: Calendar = .current, locale: Locale = .current
    ) -> String {
        let time = format(end, template: "jmm", calendar: calendar, locale: locale)
        if calendar.isDate(end, inSameDayAs: now) { return time }
        let days = end.timeIntervalSince(now) / 86_400
        let day = days > 0 && days < 6
            ? format(end, template: "EEE", calendar: calendar, locale: locale)
            : format(end, template: "EEEMMMd", calendar: calendar, locale: locale) + ","
        return "\(day) \(time)"
    }

    private static func format(_ date: Date, template: String, calendar: Calendar, locale: Locale) -> String {
        let formatter = DateFormatter()
        formatter.calendar = calendar
        formatter.timeZone = calendar.timeZone
        formatter.locale = locale
        formatter.setLocalizedDateFormatFromTemplate(template)
        return formatter.string(from: date)
    }
}

/// What the server's scheduler is doing for the account, as `GET /v1/producers/queue` says it:
/// as much as the menu bar shows. Servers from before timed pauses leave `paused_all` and
/// `ends_in` out: then it's paused until someone resumes it, or running.
public struct ProcessingStatus: Decodable, Sendable, Equatable {
    /// One pause switch: Upkeep, or a producer's work.
    public struct Switch: Decodable, Sendable, Equatable {
        public let target: String
        public let title: String
        public let paused: Bool
        /// 0 running, `ProcessingPause.forever` until someone resumes it, else seconds left.
        public let endsIn: Int

        public init(target: String, title: String, paused: Bool, endsIn: Int) {
            self.target = target
            self.title = title
            self.paused = paused
            self.endsIn = endsIn
        }

        private enum CodingKeys: String, CodingKey { case target, title, paused, endsIn }

        public init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            target = try c.decode(String.self, forKey: .target)
            title = try c.decode(String.self, forKey: .title)
            paused = try c.decodeIfPresent(Bool.self, forKey: .paused) ?? false
            endsIn = try c.decodeIfPresent(Int.self, forKey: .endsIn) ?? (paused ? ProcessingPause.forever : 0)
        }
    }

    /// One library's scans.
    public struct LibraryScans: Decodable, Sendable, Equatable {
        public let libraryId: String
        public let name: String
        public let paused: Bool
        public let endsIn: Int

        public init(libraryId: String, name: String, paused: Bool, endsIn: Int) {
            self.libraryId = libraryId
            self.name = name
            self.paused = paused
            self.endsIn = endsIn
        }

        private enum CodingKeys: String, CodingKey { case libraryId, name, paused, endsIn }

        public init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            libraryId = try c.decode(String.self, forKey: .libraryId)
            name = try c.decode(String.self, forKey: .name)
            paused = try c.decodeIfPresent(Bool.self, forKey: .paused) ?? false
            endsIn = try c.decodeIfPresent(Int.self, forKey: .endsIn) ?? (paused ? ProcessingPause.forever : 0)
        }
    }

    /// The scheduler wrote in the last 30 seconds: it's running.
    public let live: Bool
    /// "running" (nothing paused), "partly" or "paused" (every switch and every library's scans).
    public let state: String
    /// Pause all is on, and how long it has left (0 when it's off).
    public let pausedAll: Bool
    public let endsIn: Int
    /// Jobs running now, by kind (only their count is used: the decoder rewrites keys).
    public let running: [String: Int]
    public let switches: [Switch]
    public let libraries: [LibraryScans]
    /// The server can end a pause by itself: its queue says `ends_in`. A server from
    /// before that ignores `minutes`, so any pause sent there lasts until someone resumes it.
    public let timedPauses: Bool

    public init(
        live: Bool, state: String, pausedAll: Bool, endsIn: Int, running: [String: Int] = [:],
        switches: [Switch] = [], libraries: [LibraryScans] = [], timedPauses: Bool = true
    ) {
        self.live = live
        self.state = state
        self.pausedAll = pausedAll
        self.endsIn = endsIn
        self.running = running
        self.switches = switches
        self.libraries = libraries
        self.timedPauses = timedPauses
    }

    private enum CodingKeys: String, CodingKey {
        case live, state, pausedAll, endsIn, running, switches, libraries
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        live = try c.decodeIfPresent(Bool.self, forKey: .live) ?? false
        state = try c.decodeIfPresent(String.self, forKey: .state) ?? "running"
        pausedAll = try c.decodeIfPresent(Bool.self, forKey: .pausedAll) ?? false
        endsIn = try c.decodeIfPresent(Int.self, forKey: .endsIn) ?? (pausedAll ? ProcessingPause.forever : 0)
        running = try c.decodeIfPresent([String: Int].self, forKey: .running) ?? [:]
        switches = try c.decodeIfPresent([Switch].self, forKey: .switches) ?? []
        libraries = try c.decodeIfPresent([LibraryScans].self, forKey: .libraries) ?? []
        timedPauses = c.contains(.endsIn)
    }

    /// Something is paused.
    public var anyPaused: Bool { state != "running" }

    /// Pause all ends by itself.
    public var endsByItself: Bool { pausedAll && endsIn > 0 && endsIn < ProcessingPause.forever }

    /// Jobs still finishing: a pause lets what's running finish.
    public var finishing: Int { live ? running.values.reduce(0, +) : 0 }

    /// The menu bar's status line, as read at `readAt` (`ends_in` counts from then).
    public func line(
        readAt: Date, now: Date = Date(), calendar: Calendar = .current, locale: Locale = .current
    ) -> String {
        switch state {
        case "running":
            return "Running"
        case "partly":
            return "Partly paused"
        default:
            var line = finishing > 0 ? "Pausing" : "Paused"
            if endsByItself {
                let end = readAt.addingTimeInterval(TimeInterval(endsIn))
                line += " until " + ProcessingPause.when(end, now: now, calendar: calendar, locale: locale)
            }
            if finishing > 0 {
                line += ", \(finishing) job\(finishing == 1 ? "" : "s") finishing"
            }
            return line
        }
    }

    /// What stays paused when Pause all's time is up: what was paused on its own, until someone
    /// resumes it or for longer. Nothing when Pause all doesn't end by itself.
    public var staysPaused: [String] {
        guard endsByItself else { return [] }
        return switches.filter { $0.paused && $0.endsIn > endsIn }.map(\.title)
            + libraries.filter { $0.paused && $0.endsIn > endsIn }.map { "Scans of \($0.name)" }
    }

    /// The menu's line for them: "Upkeep and Scans of Beach stay paused."
    public var staysPausedLine: String? {
        let names = staysPaused
        guard !names.isEmpty else { return nil }
        let joined = ListFormatter.localizedString(byJoining: names)
        return "\(joined) \(names.count == 1 ? "stays" : "stay") paused."
    }
}

private struct PauseRequest: Encodable {
    let scope: String
    let minutes: Int?
}

extension APIClient {
    /// `GET /v1/producers/queue`: what the scheduler is doing, and what's paused.
    public func processingStatus() async throws -> ProcessingStatus {
        try await get("/v1/producers/queue")
    }

    /// Pause all of the server's processing (admins): `minutes`, 1 to a week, or
    /// `ProcessingPause.forever`. Pausing again takes this choice. What's running finishes.
    public func pauseProcessing(minutes: Int) async throws {
        let _: EmptyResponse = try await post(
            "/v1/producers/all/pause", body: PauseRequest(scope: "work", minutes: minutes)
        )
    }

    /// Resume all of it, what was paused on its own too (admins).
    public func resumeProcessing() async throws {
        let _: EmptyResponse = try await post(
            "/v1/producers/all/resume", body: PauseRequest(scope: "work", minutes: nil)
        )
    }
}
