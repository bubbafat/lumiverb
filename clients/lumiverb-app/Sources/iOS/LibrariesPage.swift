import SwiftUI
import LumiverbKit

/// Every library, a card each: tap one to open it alone. Its switch leaves it
/// out of the photos shown together, on this phone only.
struct LibrariesPage: View {
    @ObservedObject var appState: iOSAppState
    @Binding var mix: PhotosMix
    let open: (String) -> Void

    @State private var counts: [String: Int] = [:]
    /// The latest few of each, for its cover.
    @State private var latest: [String: [String]] = [:]
    /// Two beside each other; one with very large text.
    @ScaledMetric private var cardWidth = 150.0

    private var libraries: [Library] { appState.libraries }

    var body: some View {
        ScrollView {
            LazyVGrid(columns: [GridItem(.adaptive(minimum: cardWidth), spacing: 16, alignment: .top)], spacing: 24) {
                ForEach(libraries) { library in card(library) }
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 8)
        }
        .navigationTitle("Libraries")
        .navigationBarTitleDisplayMode(.large)
        .refreshable {
            // In a task of its own: a change in the list draws this page
            // again, which cancels the pull's.
            await Task {
                await appState.reloadLibraries()
                await load()
            }.value
        }
        .task { await appState.reloadLibraries() }
        .task(id: libraries.map(\.libraryId)) { await load() }
    }

    private func card(_ library: Library) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Button { open(library.libraryId) } label: {
                VStack(alignment: .leading, spacing: 8) {
                    cover(library)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(library.name)
                            .font(.headline)
                            .lineLimit(1)
                        Text(about(library))
                            .font(.subheadline)
                            .foregroundColor(.secondary)
                    }
                }
                // A wide picture is cut to its square, but would still take
                // taps meant for the card beside it.
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityElement(children: .combine)
            .accessibilityHint("Opens this library alone")

            // A library that's the only one is always shown.
            if libraries.count > 1 {
                Toggle("In Photos", isOn: Binding(
                    get: { mix.shows(library.libraryId) },
                    set: { mix.show(library.libraryId, $0) }
                ))
                .font(.subheadline)
                .accessibilityLabel("Show \(library.name) in Photos")
            }
        }
    }

    /// Its line stays, empty, until the count comes: the cards don't jump.
    private func about(_ library: Library) -> String {
        if library.isReadingIn { return "Adding your photos" }
        return counts[library.libraryId].map { "\($0.formatted()) \($0 == 1 ? "item" : "items")" } ?? " "
    }

    private func cover(_ library: Library) -> some View {
        let shown = latest[library.libraryId] ?? library.coverAssetId.map { [$0] } ?? []
        return Grid(horizontalSpacing: 2, verticalSpacing: 2) {
            ForEach(0..<2, id: \.self) { row in
                GridRow {
                    ForEach(0..<2, id: \.self) { column in
                        let place = row * 2 + column
                        Color.gray.opacity(0.15)
                            .aspectRatio(1, contentMode: .fit)
                            .overlay {
                                if place < shown.count {
                                    AuthenticatedImageView(assetId: shown[place], client: appState.client, type: .thumbnail)
                                }
                            }
                            .clipped()
                    }
                }
            }
        }
        .overlay {
            if shown.isEmpty {
                Image(systemName: "photo.on.rectangle.angled")
                    .font(.title2)
                    .foregroundColor(.secondary)
            }
        }
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .accessibilityHidden(true)
    }

    /// Each on its own: what doesn't come is left out, or stays as it was.
    private func load() async {
        guard let client = appState.client else { return }
        await withTaskGroup(of: (String, Int?, [String]?).self) { group in
            for id in libraries.map(\.libraryId) {
                group.addTask {
                    async let said: LibraryRevision? = try? client.get("/v1/libraries/\(id)/revision")
                    async let found: QueryResponse? = try? client.get("/v1/query", queryItems: [
                        URLQueryItem(name: "f", value: "library:\(id)"),
                        URLQueryItem(name: "limit", value: "4"),
                    ])
                    return await (id, said?.assetCount, found?.items.map(\.assetId))
                }
            }
            for await (id, count, clips) in group {
                if let count { counts[id] = count }
                if let clips { latest[id] = clips }
            }
        }
    }
}
