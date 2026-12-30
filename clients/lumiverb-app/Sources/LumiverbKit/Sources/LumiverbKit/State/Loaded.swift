import Foundation

/// What is known of one thing the app asks the server for: the open clip's
/// details, a person's photos, the list of projects.
///
/// It holds one rule for every screen: **"not known yet" is a state of its
/// own. It is never "no", and never "nothing".** Screens used to clear what
/// they had, then ask, and for that moment drew the blank as if it were the
/// answer: a Trash button gone and back, a heart empty then full, "No photos
/// for this person" over someone with hundreds.
///
/// How it keeps the rule:
/// - `value` is the server's answer about `subject`, nil until it is here.
///   An empty list is an answer. nil isn't one.
/// - `shown` is what to draw: this subject's answer or, until it comes, the
///   one that was on screen before it. A bar draws from `shown`, so its
///   buttons stay where they are; whatever acts uses `value` alone.
/// - `isWaiting` follows from those. No flag is set by hand, so none can
///   disagree with what is here.
/// - Whatever comes back says who it is for. An answer about something no
///   longer asked about is dropped, so a slow one can't land on whatever is
///   open by then.
///
/// A page draws one with `WhenLoaded`, which says "nothing here" only when
/// the server did. `tests/test_app_loaded.py` keeps new screens on it.
public struct Loaded<Subject: Hashable, Value> {
    /// What is asked about; nil when nothing is.
    public private(set) var subject: Subject?
    /// The server's answer about `subject`: nil until it is here.
    public private(set) var value: Value?
    /// Why the answer didn't come, or not all of it.
    public private(set) var problem: String?
    /// The answer that was on screen before `subject` was asked about.
    private var held: Value?

    public init() {}

    /// The answer to draw: `subject`'s own or, until it comes, the one
    /// before it. To act on something, read `value`.
    public var shown: Value? { value ?? held }

    /// Asked, and neither an answer nor a problem has come.
    public var isWaiting: Bool { subject != nil && value == nil && problem == nil }

    /// Ask about `subject` from here on. With `known`, an answer the app has
    /// already (seen earlier, or asked for ahead), nothing waits; a fresh
    /// one may still be on its way and replaces it. Asking again about the
    /// same subject keeps its answer on screen until the new one comes.
    public mutating func ask(_ subject: Subject, known: Value? = nil) {
        if subject != self.subject {
            if let value { held = value }
            self.subject = subject
            value = nil
        }
        if let known { value = known }
        problem = nil
    }

    /// The server's answer. False, with nothing changed, when it is about
    /// something that isn't asked about any more.
    @discardableResult
    public mutating func answer(_ value: Value, for subject: Subject) -> Bool {
        guard subject == self.subject else { return false }
        self.value = value
        problem = nil
        return true
    }

    /// The ask failed. An answer already here for this subject stays, with
    /// the problem beside it. One held over from another subject goes:
    /// nothing is coming to replace it.
    @discardableResult
    public mutating func fail(_ problem: String, for subject: Subject) -> Bool {
        guard subject == self.subject else { return false }
        self.problem = problem
        held = nil
        return true
    }

    /// Change the answer in place: something done here that the server was
    /// told of, such as a rename. False when there is no answer for
    /// `subject` to change.
    @discardableResult
    public mutating func change(for subject: Subject, _ change: (inout Value) -> Void) -> Bool {
        guard subject == self.subject, var value else { return false }
        change(&value)
        self.value = value
        return true
    }

    /// Nothing is asked about any more.
    public mutating func clear() { self = Loaded() }

    /// `subject`'s page went away. Cleared only if it is still what's asked
    /// about: a page that goes away after the next one came up mustn't empty
    /// the next one.
    public mutating func leave(_ subject: Subject) {
        if subject == self.subject { clear() }
    }
}

extension Loaded: Sendable where Subject: Sendable, Value: Sendable {}

/// The subject of a list there is one of: the projects, the favorites.
public enum TheList: Hashable, Sendable { case whole }

extension Loaded where Value: Collection {
    /// The server said there is nothing. The only time a page says so.
    public var isNone: Bool { value?.isEmpty == true }
}

extension Loaded where Value: RangeReplaceableCollection {
    /// What is listed so far; nothing until the first page is here.
    public var items: Value { value ?? Value() }

    /// A further page of a list, added to what is here. False when it is
    /// about something that isn't asked about any more.
    @discardableResult
    public mutating func add(_ page: Value, for subject: Subject) -> Bool {
        guard subject == self.subject else { return false }
        value = items + page
        return true
    }
}
