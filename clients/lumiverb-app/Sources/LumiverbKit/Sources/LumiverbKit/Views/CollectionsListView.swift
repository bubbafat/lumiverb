import SwiftUI

/// The projects a person made or was given, with a "+" button, under the
/// collections the app keeps for them (`BuiltInCollection`).
public struct CollectionsListView: View {
    @ObservedObject public var collectionsState: CollectionsState
    public let client: APIClient?

    /// The app's own collections to list above the projects. The iPhone
    /// lists them; the Mac's sidebar has its own ways to them.
    public let builtIn: [BuiltInCollection]
    /// Those with no page of their own to push: tapped, this is done instead
    /// (the iPhone's People is a tab).
    public let elsewhere: [BuiltInCollection: () -> Void]
    /// Only an editor or admin of the account can make one.
    public let canCreate: Bool

    @State private var showCreateSheet = false

    public init(
        collectionsState: CollectionsState,
        client: APIClient?,
        builtIn: [BuiltInCollection] = [],
        elsewhere: [BuiltInCollection: () -> Void] = [:],
        canCreate: Bool
    ) {
        self.collectionsState = collectionsState
        self.client = client
        self.builtIn = builtIn
        self.elsewhere = elsewhere
        self.canCreate = canCreate
    }

    public var body: some View {
        List {
            if !builtIn.isEmpty {
                Section {
                    ForEach(builtIn) { collection in
                        if let open = elsewhere[collection] {
                            // Drawn as the rows that push a page are.
                            Button(action: open) {
                                HStack {
                                    row(collection)
                                    Spacer()
                                    Image(systemName: "chevron.right")
                                        .font(.system(size: 14, weight: .semibold))
                                        .foregroundStyle(.tertiary)
                                        .padding(.trailing, 2)
                                }
                                .contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                        } else {
                            NavigationLink(value: collection) { row(collection) }
                        }
                    }
                }
            }

            if !collectionsState.ownCollections.isEmpty {
                Section("My projects") {
                    ForEach(collectionsState.ownCollections) { col in
                        collectionRow(col)
                    }
                }
            }

            if !collectionsState.sharedCollections.isEmpty {
                Section("Shared with me") {
                    ForEach(collectionsState.sharedCollections) { col in
                        collectionRow(col)
                    }
                }
            }

            // Said only when the server said so (`Loaded.isNone`); a list
            // that didn't come says why.
            if collectionsState.projects.isNone {
                Text("No projects yet")
                    .foregroundColor(.secondary)
                    .frame(maxWidth: .infinity, alignment: .center)
                    .padding()
            } else if collectionsState.projects.value == nil, let problem = collectionsState.projects.problem {
                DidNotLoad(problem) { await collectionsState.loadCollections() }
            }
        }
        .overlay {
            if collectionsState.projects.isWaiting {
                WaitingView()
            }
        }
        .toolbar {
            if canCreate {
                ToolbarItem(placement: .automatic) {
                    Button {
                        showCreateSheet = true
                    } label: {
                        Label("New project", systemImage: "plus")
                    }
                }
            }
        }
        .sheet(isPresented: $showCreateSheet) {
            CreateCollectionSheet(collectionsState: collectionsState)
        }
        .task {
            await collectionsState.loadCollections()
        }
    }

    @ViewBuilder
    private func collectionRow(_ col: Project) -> some View {
        #if os(iOS)
        // iOS uses NavigationLink so the row pushes a destination
        // (CollectionDetailView) wired by the host app via
        // `.navigationDestination(for: CollectionDetailRoute.self)`.
        // The destination view's `.task` calls `openCollectionDetail`
        // to load the data.
        NavigationLink(value: CollectionDetailRoute(collectionId: col.projectId)) {
            collectionRowLabel(col)
        }
        #else
        // macOS uses the section-switch flow: tapping calls
        // `openCollectionDetail`, and BrowseWindow's `.onChange` of
        // `collectionsState.openCollection` flips the sidebar section
        // to `.collectionDetail`.
        Button {
            Task { await collectionsState.openCollectionDetail(col) }
        } label: {
            collectionRowLabel(col)
        }
        .buttonStyle(.plain)
        #endif
    }

    @ViewBuilder
    private func collectionRowLabel(_ col: Project) -> some View {
        HStack {
            VStack(alignment: .leading, spacing: 2) {
                Text(col.name)
                    .lineLimit(1)
                Text("\(col.assetCount) item\(col.assetCount == 1 ? "" : "s")")
                    .font(.caption)
                    .foregroundColor(.secondary)
            }
            Spacer()
            if col.parsedVisibility == .shared {
                Image(systemName: "person.2")
                    .font(.caption)
                    .foregroundColor(.secondary)
            } else if col.parsedVisibility == .public {
                Image(systemName: "globe")
                    .font(.caption)
                    .foregroundColor(.secondary)
            }
        }
    }
}

/// Marker type for a single collection's detail navigation destination.
/// Wraps just the project id, so the route stays the same while the
/// project's metadata (name, asset count) changes.
public struct CollectionDetailRoute: Hashable, Sendable {
    public let collectionId: String
    public init(collectionId: String) {
        self.collectionId = collectionId
    }
}

/// A collection the app keeps for a person, beside the projects they make, in
/// the order they are listed. `CollectionsListView` lists the ones it is
/// given, and the host app draws each one's page
/// (`.navigationDestination(for: BuiltInCollection.self)`), which keeps those
/// pages out of LumiverbKit, or says what a tap does instead (`elsewhere`).
/// Another one is another case.
public enum BuiltInCollection: String, CaseIterable, Hashable, Identifiable, Sendable {
    case favorites, recentlyAdded, memories, people

    public var id: String { rawValue }

    public var name: String {
        switch self {
        case .favorites: "Favorites"
        case .recentlyAdded: "Recently Added"
        case .memories: "Memories"
        case .people: "People"
        }
    }

    /// One line on what is in it.
    public var said: String {
        switch self {
        case .favorites: "Photos you marked with a heart"
        case .recentlyAdded: "Newest first, by the day they were added"
        case .memories: "This week in past years"
        case .people: "The people in your photos"
        }
    }

    var systemImage: String {
        switch self {
        case .favorites: "heart.fill"
        case .recentlyAdded: "square.and.arrow.down"
        case .memories: "clock.arrow.circlepath"
        case .people: "person.2.fill"
        }
    }

    var tint: Color {
        switch self {
        case .favorites: Theme.favorite
        case .recentlyAdded, .memories, .people: Theme.accent
        }
    }
}

extension CollectionsListView {
    /// One of the app's own collections: its sign, its name and what is in it.
    fileprivate func row(_ collection: BuiltInCollection) -> some View {
        HStack(spacing: 12) {
            Image(systemName: collection.systemImage)
                .foregroundColor(collection.tint)
                .frame(width: 30, height: 30)
                .background(collection.tint.opacity(0.15))
                .clipShape(RoundedRectangle(cornerRadius: 6))
            VStack(alignment: .leading, spacing: 2) {
                Text(collection.name)
                    .lineLimit(1)
                Text(collection.said)
                    .font(.caption)
                    .foregroundColor(.secondary)
            }
        }
    }
}

// MARK: - Create collection sheet

struct CreateCollectionSheet: View {
    @ObservedObject var collectionsState: CollectionsState
    @Environment(\.dismiss) private var dismiss

    @State private var name = ""

    var body: some View {
        VStack(spacing: 16) {
            Text("New project")
                .font(.headline)

            TextField("Name", text: $name)
                .textFieldStyle(.roundedBorder)

            HStack {
                Button("Cancel") { dismiss() }
                    .keyboardShortcut(.cancelAction)
                Spacer()
                Button("Create") {
                    Task {
                        _ = await collectionsState.createCollection(name: name)
                        dismiss()
                    }
                }
                .keyboardShortcut(.defaultAction)
                .disabled(name.trimmingCharacters(in: .whitespaces).isEmpty)
            }
        }
        .padding()
        .frame(minWidth: 300)
    }
}
