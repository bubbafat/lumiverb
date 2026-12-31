import SwiftUI
import LumiverbKit

/// About one library: its cover and name, what can be done with it, how much
/// is in it, and (for its admins) who can open it. A viewer sees no folder or
/// scan; the demo no role either, having no account.
struct LibraryDetailsView: View {
    @ObservedObject var appState: iOSAppState
    let libraryId: String
    /// Back to its photos, with the search panel open.
    let search: () -> Void

    @Environment(\.readsOnly) private var readsOnly
    @State private var count: Int?
    @State private var dates: String?
    @State private var people: [LibraryAccess.Person] = []
    @State private var showsEveryone = false
    @State private var isRenaming = false
    @State private var newName = ""
    @State private var problem: String?

    /// From the list each time, so a new name shows at once.
    private var library: Library? { appState.libraries.first { $0.libraryId == libraryId } }
    private var roles: Roles { Roles(account: appState.currentUser?.role, libraries: appState.libraries) }
    private var canEdit: Bool { !readsOnly && roles.edits(library: libraryId) }

    var body: some View {
        List {
            if let library {
                Section { header(library) }
                    .listRowBackground(Color.clear)
                about(library)
                if !people.isEmpty { access }
            }
        }
        .navigationTitle("Details")
        .navigationBarTitleDisplayMode(.inline)
        .task { await load() }
        .refreshable {
            await load()
            await appState.reloadLibraries()
        }
        .alert("Change name", isPresented: $isRenaming) {
            TextField("Name", text: $newName)
            Button("Cancel", role: .cancel) {}
            Button("Save") { Task { await rename() } }
        }
        .alert("Couldn't change the name", isPresented: Binding(
            get: { problem != nil }, set: { if !$0 { problem = nil } }
        )) {
            Button("OK", role: .cancel) {}
        } message: {
            Text(problem ?? "")
        }
    }

    // MARK: - Cover, name and buttons

    private func header(_ library: Library) -> some View {
        VStack(spacing: 8) {
            Theme.placeholder
                .frame(width: 120, height: 120)
                .overlay {
                    if let cover = library.coverAssetId {
                        AuthenticatedImageView(assetId: cover, client: appState.client, type: .thumbnail)
                    } else {
                        Image(systemName: "photo.on.rectangle.angled").foregroundColor(.secondary)
                    }
                }
                .clipShape(RoundedRectangle(cornerRadius: 20))
                .accessibilityHidden(true)

            Text(library.name)
                .font(.title2.weight(.semibold))
                .multilineTextAlignment(.center)
                .accessibilityAddTraits(.isHeader)

            if canEdit {
                Button("Change name") {
                    newName = library.name
                    isRenaming = true
                }
                .font(.subheadline)
                .frame(minHeight: 32)
            }

            HStack(alignment: .top, spacing: 28) {
                Button(action: search) { round("Search", icon: "magnifyingglass") }
                if let server = appState.client?.baseURL {
                    ShareLink(item: ClipLink.library(server: server, libraryId: libraryId)) {
                        round("Share link", icon: "square.and.arrow.up")
                    }
                    if canEdit {
                        Link(destination: ClipLink.librarySettings(server: server, libraryId: libraryId)) {
                            round("Settings", icon: "gearshape")
                        }
                        .accessibilityHint("Opens the web page")
                    }
                }
            }
            .padding(.top, 8)
        }
        .buttonStyle(.borderless) // each its own button, not the whole row
        .frame(maxWidth: .infinity)
    }

    private func round(_ name: String, icon: String) -> some View {
        VStack(spacing: 6) {
            SignBox(icon, side: 48, font: .title3, tint: .primary, fill: .quaternary, in: Circle())
            Text(name).font(.caption)
        }
        .foregroundColor(.primary)
        .frame(minWidth: 64)
        // Three side by side, as a bar's icons: past this their words break.
        .dynamicTypeSize(Theme.barText)
        .contentShape(Rectangle())
    }

    // MARK: - What's in it

    private func about(_ library: Library) -> some View {
        Section {
            LabeledContent("Photos and videos") {
                if let count { Text(count.formatted()) } else { ProgressView() }
            }
            if let dates { LabeledContent("Taken", value: dates) }
            if canEdit {
                LabeledContent("Last scan", value: library.lastScanAt.flatMap { timeAgo($0) } ?? "Not yet")
                if library.scansPaused == true { LabeledContent("Scans", value: "Paused") }
                LabeledContent("Folder") {
                    Text(library.rootPath).textSelection(.enabled)
                }
            }
            if !readsOnly, let role = roles.role(on: libraryId) {
                LabeledContent("Your role", value: role.capitalized)
            }
        }
    }

    // MARK: - Who can open it

    private static let firstFew = 5

    private var access: some View {
        Section("People with access") {
            ForEach(showsEveryone ? people : Array(people.prefix(Self.firstFew))) { person in
                LabeledContent(person.email, value: person.role.capitalized)
            }
            if people.count > Self.firstFew, !showsEveryone {
                Button("See all \(people.count)") { withAnimation { showsEveryone = true } }
            }
        }
    }

    // MARK: - Asking the server

    /// Each on its own: one that doesn't come leaves out its line, not the page.
    private func load() async {
        guard let client = appState.client else { return }
        async let size: LibraryRevision? = try? client.get("/v1/libraries/\(libraryId)/revision")
        async let first = taken(first: true, client)
        async let last = taken(first: false, client)
        if let size = await size { count = size.assetCount }
        if let from = await first, let to = await last { dates = from == to ? from : "\(from) – \(to)" }
        if !readsOnly, roles.administers(library: libraryId) {
            let access: LibraryAccess? = try? await client.get("/v1/libraries/\(libraryId)/people")
            if let access { people = access.withAccess }
        }
    }

    /// The day of its first or last photo; nil when none says when it was taken.
    private func taken(first: Bool, _ client: APIClient) async -> String? {
        var oldestOrNewest = BrowseFilter()
        oldestOrNewest.sortDirection = first ? "asc" : "desc"
        let items = oldestOrNewest.queryItems(libraryId: libraryId, pathPrefix: nil, after: nil, limit: 1)
        let found: QueryResponse? = try? await client.get("/v1/query", queryItems: items)
        return found?.items.first?.takenAt.flatMap { takenAtText($0, date: .medium, time: .none) }
    }

    private func rename() async {
        let name = newName.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !name.isEmpty, name != library?.name else { return }
        do {
            try await appState.renameLibrary(libraryId, to: name)
        } catch {
            problem = APIError.said(error)
        }
    }
}
