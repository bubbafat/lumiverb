import XCTest
@testable import LumiverbKit

/// What a request sent: URLSession may hand a POST's body over as a stream.
private func sent(_ request: URLRequest) -> Data? {
    if let body = request.httpBody, !body.isEmpty { return body }
    guard let stream = request.httpBodyStream else { return nil }
    stream.open()
    defer { stream.close() }
    var data = Data()
    var buffer = [UInt8](repeating: 0, count: 4096)
    while stream.hasBytesAvailable {
        let read = stream.read(&buffer, maxLength: buffer.count)
        if read <= 0 { break }
        data.append(buffer, count: read)
    }
    return data
}

/// A name box offers the people already named like what's typed, and a name
/// someone has means them: typing it again made a second person of that name.
@MainActor
final class NamedLikeTests: XCTestCase {

    /// What the app asked, in order.
    private final class Asked: @unchecked Sendable {
        private let lock = NSLock()
        private var list: [(method: String, url: URL, body: [String: Any])] = []
        func add(_ request: URLRequest) {
            let body = sent(request).flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] } ?? [:]
            lock.withLock { list.append((request.httpMethod ?? "GET", request.url!, body)) }
        }
        var lookups: [[String: String]] {
            lock.withLock { list.filter { $0.method == "GET" && $0.url.path == "/v1/people" } }.map { asked in
                let items = URLComponents(url: asked.url, resolvingAgainstBaseURL: false)!.queryItems ?? []
                return Dictionary(uniqueKeysWithValues: items.map { ($0.name, $0.value ?? "") })
            }
        }
        var named: [(path: String, body: [String: Any])] {
            lock.withLock { list.filter { $0.method == "POST" } }.map { ($0.url.path, $0.body) }
        }
    }

    override func tearDown() {
        MockURLProtocol.requestHandler = nil
        MockURLProtocol.answersForServer = true
        super.tearDown()
    }

    private nonisolated static func person(_ id: String, _ name: String, _ photos: Int = 1) -> String {
        #"{"person_id": "\#(id)", "display_name": "\#(name)", "face_count": \#(photos), "representative_face_id": null, "representative_asset_id": null, "confirmation_count": 0, "can_edit": true}"#
    }

    /// A server that answers a look-up with `people` (or `status`), and takes a naming. `api`: what it says it can do.
    private func server(_ asked: Asked, people: [String], status: Int = 200, api: Int = AppAPI.number) -> APIClient {
        MockURLProtocol.answersForServer = false  // this one says its own number
        MockURLProtocol.requestHandler = { @Sendable request in
            asked.add(request)
            let naming = request.httpMethod == "POST"
            let numbers = request.url?.path == "/v1/server"
            let body = numbers ? #"{"api": \#(api), "oldest_api": 1}"#
                : naming ? Self.person("per_named", "Whoever")
                : status == 200 ? #"{"items": [\#(people.joined(separator: ","))], "next_cursor": null}"#
                : #"{"error": {"code": "refused", "message": "The reason.", "details": {}}}"#
            return (HTTPURLResponse(url: request.url!, statusCode: numbers ? 200 : naming ? 201 : status,
                                    httpVersion: nil, headerFields: ["Content-Type": "application/json"])!,
                    Data(body.utf8))
        }
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [MockURLProtocol.self]
        return APIClient(baseURL: URL(string: "https://lumiverb.test")!, session: URLSession(configuration: config),
                         accessToken: "jwt")
    }

    private func one(_ name: String) throws -> PersonItem {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(PersonItem.self, from: Data(Self.person("per_1", name).utf8))
    }

    // MARK: - Looking up

    func testAsksForTheNearestNamesFirst() async {
        let asked = Asked()
        let client = server(asked, people: [Self.person("per_e", "Marion Quill", 578), Self.person("per_s", "Kim Marion", 40)])

        let found = await PersonItem.named(like: "  Mari ", client: client)

        XCTAssertEqual(found.map(\.personId), ["per_e", "per_s"], "in the server's order")
        XCTAssertEqual(asked.lookups, [["q": "Mari", "order": "match", "limit": "4"]])
    }

    func testAServerFromBeforeNearestNamesIsAskedWhatItKnows() async {
        // It refuses a parameter it doesn't know (400 not_understood), so `order` isn't sent to it.
        let asked = Asked()
        let client = server(asked, people: [Self.person("per_e", "Marion Quill", 578)], api: AddedIn.namesNearest - 1)

        let found = await PersonItem.named(like: "Mari", client: client)

        XCTAssertEqual(found.map(\.personId), ["per_e"])
        XCTAssertEqual(asked.lookups, [["q": "Mari", "limit": "4"]])
    }

    func testNothingTypedAsksNothing() async {
        let asked = Asked()
        let client = server(asked, people: [Self.person("per_e", "Marion Quill")])

        for typed in ["", "   ", "\n"] {
            let found = await PersonItem.named(like: typed, client: client)
            XCTAssertTrue(found.isEmpty)
        }
        let none = await PersonItem.named(like: "Mari", client: nil)
        XCTAssertTrue(none.isEmpty)
        XCTAssertTrue(asked.lookups.isEmpty)
    }

    func testWhileTypingOnlyTheLastLettersAreLookedUp() async {
        let asked = Asked()
        let client = server(asked, people: [Self.person("per_e", "Marion Quill")])

        // What a name box does: each letter cancels the look-up for the one before.
        let first = Task { await PersonItem.named(likeTyped: "Ma", client: client) }
        first.cancel()
        let overtaken = await first.value
        let found = await PersonItem.named(likeTyped: "Mar", client: client)
        let cleared = await PersonItem.named(likeTyped: "  ", client: client)

        XCTAssertNil(overtaken, "nil: what's shown stays as it is")
        XCTAssertEqual(found?.map(\.personId), ["per_e"])
        XCTAssertEqual(cleared?.count, 0, "an emptied box shows no one")
        XCTAssertEqual(asked.lookups.map { $0["q"] }, ["Mar"])
    }

    func testAServerThatCannotSayOffersNoOne() async {
        let found = await PersonItem.named(like: "Mari", client: server(Asked(), people: [], status: 500))
        XCTAssertTrue(found.isEmpty)
    }

    // MARK: - Whose name it is

    func testANameIsTheirsWhateverItsCaseAccentsOrSpaces() throws {
        let zoe = try one("Zoë  Lindqvist")
        for typed in ["Zoë Lindqvist", "zoe lindqvist", " ZOE   LINDQVIST ", "Zoe\u{00A0}Lindqvist"] {
            XCTAssertTrue(zoe.isNamed(typed), typed)
        }
        for typed in ["Zoe", "Zoe Lindqvis", "Zoe Lindqvistz", "Lindqvist Zoe", ""] {
            XCTAssertFalse(zoe.isNamed(typed), typed)
        }
        XCTAssertFalse(try one("").isNamed(""), "no name is no one's")
    }

    func testWhoHasTheNameIsTheOneOfThatNameNotTheNearest() async {
        let near = [Self.person("per_long", "Marion Quill", 578), Self.person("per_eve", "marion", 3)]

        let exact = await PersonItem.whoIs("Marion", client: server(Asked(), people: near))
        XCTAssertEqual(exact?.personId, "per_eve")
        let none = await PersonItem.whoIs("Mari", client: server(Asked(), people: near))
        XCTAssertNil(none, "part of a name is no one's name")
    }

    // MARK: - The list's last row: a new person

    func testWhatIsTypedIsOfferedAsANewPersonUnlessSomeoneListedHasThatName() throws {
        let listed = [try one("Marion Quill")]

        XCTAssertEqual(PersonItem.newName(typed: " Mar ", among: listed), "Mar", "part of her name isn't her name")
        XCTAssertEqual(PersonItem.newName(typed: "Ottilie", among: []), "Ottilie")
        for typed in ["Marion Quill", " marion  quill ", "MARION QUILL"] {
            XCTAssertNil(PersonItem.newName(typed: typed, among: listed), "her own row is the one to pick: \(typed)")
        }
        for typed in ["", "   ", "\n"] {
            XCTAssertNil(PersonItem.newName(typed: typed, among: listed), "nothing typed, no one to make")
        }
    }

    func testTheRowSaysWhatItDoes() {
        XCTAssertEqual(NamedLikeList.newPerson("Mar"), "New person \u{201C}Mar\u{201D}")
    }

    // MARK: - Naming a cluster by what was typed

    func testTypingANameSomeoneHasNamesThemAsThatPerson() async {
        let asked = Asked()
        let state = ClusterReviewState(client: server(asked, people: [Self.person("per_e", "Marion Quill", 578)]))

        await state.tagCluster("fc_a", as: " marion quill ")

        XCTAssertEqual(asked.named.map(\.path), ["/v1/faces/clusters/fc_a/name"])
        XCTAssertEqual(asked.named.first?.body["person_id"] as? String, "per_e")
        XCTAssertNil(asked.named.first?.body["display_name"] as? String, "no second Marion Quill")
        XCTAssertTrue(state.pendingMutations.isEmpty)
    }

    func testTypingANewNameMakesANewPerson() async {
        let asked = Asked()
        let state = ClusterReviewState(client: server(asked, people: [Self.person("per_e", "Marion Quill", 578)]))

        await state.tagCluster("fc_a", as: "Marion Qui")

        XCTAssertEqual(asked.named.first?.body["display_name"] as? String, "Marion Qui")
        XCTAssertNil(asked.named.first?.body["person_id"] as? String)
        XCTAssertTrue(state.pendingMutations.isEmpty)
    }

    func testANameIsStillGivenWhenTheLookUpFails() async {
        let asked = Asked()
        let state = ClusterReviewState(client: server(asked, people: [], status: 500))

        await state.tagCluster("fc_a", as: "Marion Quill")

        XCTAssertEqual(asked.named.first?.body["display_name"] as? String, "Marion Quill")
    }

    func testNothingTypedNamesNothing() async {
        let asked = Asked()
        let state = ClusterReviewState(client: server(asked, people: []))

        await state.tagCluster("fc_a", as: "   ")

        XCTAssertTrue(asked.named.isEmpty && asked.lookups.isEmpty)
        XCTAssertTrue(state.pendingMutations.isEmpty)
    }
}
