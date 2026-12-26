import SwiftUI
import LumiverbKit

/// Every library: tap one to open it alone. Its switch leaves it out of the
/// photos shown together, on this phone only.
struct LibrariesSheet: View {
    @ObservedObject var appState: iOSAppState
    @Binding var mix: PhotosMix
    let open: (String) -> Void

    @Environment(\.dismiss) private var dismiss
    @State private var counts: [String: Int] = [:]

    private var libraries: [Library] { appState.libraries }

    var body: some View {
        NavigationStack {
            List {
                Section {
                    ForEach(libraries) { library in row(library) }
                } header: {
                    HStack {
                        Spacer()
                        Text("In Photos")
                    }
                    .textCase(nil)
                    .accessibilityHidden(true) // each switch says so
                }
            }
            .listStyle(.plain)
            .navigationTitle("Libraries")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { dismiss() }
                }
            }
            .refreshable {
                await appState.reloadLibraries()
                await count()
            }
        }
        .presentationDetents([.medium, .large])
        .task(id: libraries.map(\.libraryId)) { await count() }
    }

    private func row(_ library: Library) -> some View {
        let isShown = mix.shows(library.libraryId, of: libraries)
        return HStack(spacing: 12) {
            Button { open(library.libraryId) } label: {
                HStack(spacing: 12) {
                    cover(library)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(library.name)
                            .font(.headline)
                            .lineLimit(2)
                        if library.isReadingIn {
                            Text("Adding your photos")
                                .font(.subheadline)
                                .foregroundColor(.secondary)
                        } else if let count = counts[library.libraryId] {
                            Text("\(count.formatted()) photos and videos")
                                .font(.subheadline)
                                .foregroundColor(.secondary)
                        }
                    }
                    Spacer(minLength: 0)
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityElement(children: .combine)
            .accessibilityHint("Opens this library alone")

            Toggle("Show \(library.name) in Photos", isOn: Binding(
                get: { isShown },
                set: { mix.show(library.libraryId, $0, of: libraries) }
            ))
            .labelsHidden()
            // Photos always shows at least one.
            .disabled(isShown && mix.shown(of: libraries).count == 1)
        }
    }

    private func cover(_ library: Library) -> some View {
        Color.gray.opacity(0.2)
            .frame(width: 56, height: 56)
            .overlay {
                if let cover = library.coverAssetId {
                    AuthenticatedImageView(assetId: cover, client: appState.client, type: .thumbnail)
                } else {
                    Image(systemName: "photo.on.rectangle.angled").foregroundColor(.secondary)
                }
            }
            .clipShape(RoundedRectangle(cornerRadius: 10))
            .accessibilityHidden(true)
    }

    /// Each on its own: one that doesn't come leaves out its line.
    private func count() async {
        guard let client = appState.client else { return }
        await withTaskGroup(of: (String, Int?).self) { group in
            for id in libraries.map(\.libraryId) {
                group.addTask {
                    let said: LibraryRevision? = try? await client.get("/v1/libraries/\(id)/revision")
                    return (id, said?.assetCount)
                }
            }
            for await (id, count) in group where count != nil { counts[id] = count }
        }
    }
}
