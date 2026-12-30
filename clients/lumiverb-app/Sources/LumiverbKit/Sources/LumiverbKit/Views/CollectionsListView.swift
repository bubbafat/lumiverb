import SwiftUI

/// The projects a person made or was given, with a "+" button, under the
/// collections the app keeps for them (`BuiltInCollection`).
public struct CollectionsListView: View {
    @ObservedObject public var collectionsState: CollectionsState
    public let client: APIClient?

    /// The app's own collections to list above the projects. The iPhone
    /// lists them; the Mac's sidebar has its own ways to them.
    public let builtIn: [BuiltInCollection]
    /// Only an editor or admin of the account can make one.
    public let canCreate: Bool

    @State private var showCreateSheet = false

    public init(
        collectionsState: CollectionsState,
        client: APIClient?,
        builtIn: [BuiltInCollection] = [],
        canCreate: Bool
    ) {
        self.collectionsState = collectionsState
        self.client = client
        self.builtIn = builtIn
        self.canCreate = canCreate
    }

    public var body: some View {
        List {
            if !builtIn.isEmpty {
                Section {
                    ForEach(builtIn) { collection in
                        NavigationLink(value: collection) {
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

/// A collection the app keeps for a person, beside the projects they make.
/// `CollectionsListView` lists the ones it is given, and the host app draws
/// each one's page (`.navigationDestination(for: BuiltInCollection.self)`),
/// which keeps those pages out of LumiverbKit. Another one is another case.
public enum BuiltInCollection: String, CaseIterable, Hashable, Identifiable, Sendable {
    case favorites, memories

    public var id: String { rawValue }

    public var name: String {
        switch self {
        case .favorites: "Favorites"
        case .memories: "Memories"
        }
    }

    /// One line on what is in it.
    public var said: String {
        switch self {
        case .favorites: "Photos you marked with a heart"
        case .memories: "This week in past years"
        }
    }

    var systemImage: String {
        switch self {
        case .favorites: "heart.fill"
        case .memories: "clock.arrow.circlepath"
        }
    }

    var tint: Color {
        switch self {
        case .favorites: Theme.favorite
        case .memories: Theme.accent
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
