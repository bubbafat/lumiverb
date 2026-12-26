import SwiftUI
import LumiverbKit

/// Search and filters for one library, above its own photos: they narrow as
/// each is picked. What's picked stays above them as chips when this closes
/// (`FilterChicletBar`).
struct LibrarySearchPanel: View {
    @ObservedObject var browseState: BrowseState
    let library: Library
    /// Who is in it, most photos first.
    let people: [PersonItem]
    let client: APIClient?
    /// Carries these words and filters on to every library; nil when this is
    /// the only one.
    let searchAll: ((String) -> Void)?
    let close: () -> Void

    /// The demo's viewer has no favorites.
    @Environment(\.readsOnly) private var readsOnly
    @State private var words: String
    @State private var choosingDates = false

    init(browseState: BrowseState, library: Library, people: [PersonItem], client: APIClient?,
         searchAll: ((String) -> Void)?, close: @escaping () -> Void) {
        self.browseState = browseState
        self.library = library
        self.people = people
        self.client = client
        self.searchAll = searchAll
        self.close = close
        _words = State(initialValue: browseState.wordsSearched)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 12) {
                field
                Button("Done") {
                    search()
                    close()
                }
                .frame(minHeight: 44)
            }
            .padding(.horizontal)

            if !people.isEmpty { faces }
            kinds

            if let searchAll {
                Button {
                    searchAll(words)
                } label: {
                    Label("Search all libraries", systemImage: "magnifyingglass")
                        .font(.subheadline)
                        .frame(minHeight: 32)
                }
                .padding(.horizontal)
            }
        }
        .padding(.vertical, 8)
        .background(.bar)
        .sheet(isPresented: $choosingDates) {
            ChooseDates(filter: browseState.filters) { from, to in
                change { $0.dateFrom = from; $0.dateTo = to }
            }
        }
        // Cleared from the page: "Clear search" when nothing was found.
        .onChange(of: browseState.wordsSearched) { _, now in words = now }
    }

    private var field: some View {
        HStack(spacing: 8) {
            Image(systemName: "magnifyingglass")
                .foregroundColor(.secondary)
                .accessibilityHidden(true)
            TextField("Search \(library.name)", text: $words)
                .submitLabel(.search)
                .autocorrectionDisabled()
                .onSubmit(search)
            if !words.isEmpty {
                Button {
                    words = ""
                    search()
                } label: {
                    Image(systemName: "xmark.circle.fill")
                        .foregroundColor(.secondary)
                        .frame(minWidth: 32, minHeight: 44)
                        .contentShape(Rectangle())
                }
                .accessibilityLabel("Clear")
            }
        }
        .padding(.leading, 12)
        .padding(.trailing, 6)
        .frame(minHeight: 44)
        .background(.quaternary, in: RoundedRectangle(cornerRadius: 12))
    }

    private var faces: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            LazyHStack(alignment: .top, spacing: 14) {
                ForEach(people) { person in
                    let picked = browseState.filters.personId == person.personId
                    Button {
                        change {
                            $0.personId = picked ? nil : person.personId
                            $0.personDisplayName = picked ? nil : person.displayName
                        }
                    } label: {
                        VStack(spacing: 4) {
                            FaceThumbnailView(faceId: person.representativeFaceId, client: client)
                                .frame(width: 56, height: 56)
                                .clipShape(Circle())
                                .overlay {
                                    if picked { Circle().strokeBorder(Color.accentColor, lineWidth: 3) }
                                }
                            Text(person.displayName)
                                .font(.caption2)
                                .foregroundColor(picked ? .primary : .secondary)
                                .lineLimit(1)
                                .frame(width: 60)
                        }
                    }
                    .buttonStyle(.plain)
                    .accessibilityAddTraits(picked ? .isSelected : [])
                }
            }
            .padding(.horizontal)
        }
        .frame(height: 78)
    }

    private var kinds: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                kind("Photos", icon: "photo", "image")
                kind("Videos", icon: "video", "video")
                if !readsOnly {
                    let on = browseState.filters.favorite == true
                    Button { change { $0.favorite = on ? nil : true } } label: {
                        pill("Favorites", icon: on ? "heart.fill" : "heart", on: on)
                    }
                    .accessibilityAddTraits(on ? .isSelected : [])
                }
                dates
            }
            .buttonStyle(.plain)
            .padding(.horizontal)
        }
    }

    private func kind(_ name: String, icon: String, _ type: String) -> some View {
        let on = browseState.filters.mediaType == type
        return Button { change { $0.mediaType = on ? nil : type } } label: {
            pill(name, icon: icon, on: on)
        }
        .accessibilityAddTraits(on ? .isSelected : [])
    }

    private var dates: some View {
        let said = browseState.filters.datesSaid
        return Menu {
            ForEach(DateChoice.allCases) { choice in
                Button(choice.rawValue) {
                    let days = choice.days()
                    change { $0.dateFrom = days.from; $0.dateTo = days.to }
                }
            }
            Button("Choose dates…") { choosingDates = true }
            if said != nil {
                Divider()
                Button("Any date") { change { $0.dateFrom = nil; $0.dateTo = nil } }
            }
        } label: {
            pill(said ?? "Dates", icon: "calendar", on: said != nil)
        }
    }

    private func pill(_ name: String, icon: String, on: Bool) -> some View {
        Label(name, systemImage: icon)
            .font(.subheadline)
            .lineLimit(1)
            .padding(.horizontal, 12)
            .frame(minHeight: 36)
            .foregroundColor(on ? .white : .primary)
            .background(on ? AnyShapeStyle(Color.accentColor) : AnyShapeStyle(.quaternary), in: Capsule())
            .contentShape(Capsule())
    }

    /// One change to the filters, so the photos are asked for once.
    private func change(_ build: (inout BrowseFilter) -> Void) {
        var filters = browseState.filters
        build(&filters)
        browseState.filters = filters
    }

    /// Search for what's typed, unless that's what is shown already.
    private func search() {
        guard words.trimmingCharacters(in: .whitespacesAndNewlines) != browseState.wordsSearched else { return }
        Task { await browseState.search(for: words) }
    }
}

/// A first and a last day.
private struct ChooseDates: View {
    let show: (String, String) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var from: Date
    @State private var to: Date

    init(filter: BrowseFilter, show: @escaping (String, String) -> Void) {
        self.show = show
        let today = Date()
        _from = State(initialValue: filter.dateFrom.flatMap { DateChoice.date($0) } ?? today)
        _to = State(initialValue: filter.dateTo.flatMap { DateChoice.date($0) } ?? today)
    }

    var body: some View {
        NavigationStack {
            Form {
                DatePicker("From", selection: $from, displayedComponents: .date)
                DatePicker("To", selection: $to, displayedComponents: .date)
            }
            .navigationTitle("Dates")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Show") {
                        show(DateChoice.day(min(from, to)), DateChoice.day(max(from, to)))
                        dismiss()
                    }
                }
            }
        }
        .presentationDetents([.medium])
    }
}
