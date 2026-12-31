import SwiftUI
import LumiverbKit

/// What a search is narrowed by: who is in the photos, photos or videos,
/// favorites and dates. A tap picks each, another lets go of it.
struct FilterPicks: View {
    @ObservedObject var browseState: BrowseState
    /// Who is in them, most photos first.
    let people: [PersonItem]
    let client: APIClient?
    /// The faces wait behind a People button: there are photos under these,
    /// which need the room.
    var foldsPeople = false

    /// The demo's viewer has no favorites.
    @Environment(\.readsOnly) private var readsOnly
    /// A name's line under a face: taller with larger text.
    @ScaledMetric(relativeTo: .caption2) private var nameHeight = 18.0
    /// And wider, up to where two faces still fit side by side.
    @ScaledMetric(relativeTo: .caption2) private var nameWidth = 60.0
    @State private var showsPeople = false
    @State private var choosingDates = false

    /// Someone picked elsewhere is named here too.
    private var hasPeople: Bool { !people.isEmpty || browseState.filters.personId != nil }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if !foldsPeople, !people.isEmpty { faces }
            kinds
            if foldsPeople, showsPeople, !isOn(.people), !people.isEmpty { faces }
        }
        .sheet(isPresented: $choosingDates) {
            ChooseDates(filter: browseState.filters) { from, to in
                change { $0.dateFrom = from; $0.dateTo = to }
            }
        }
        .onChange(of: foldsPeople) { showsPeople = false }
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
                        if foldsPeople { withAnimation { showsPeople = false } }
                    } label: {
                        VStack(spacing: 4) {
                            FaceThumbnailView(faceId: person.representativeFaceId, client: client)
                                .frame(width: 56, height: 56)
                                .clipShape(Circle())
                                .overlay {
                                    if picked { Circle().strokeBorder(Theme.accent, lineWidth: 3) }
                                }
                            Text(person.displayName)
                                .font(.caption2.weight(picked ? .semibold : .regular))
                                .lineLimit(1)
                                .frame(width: min(nameWidth, 150))
                        }
                    }
                    .buttonStyle(.plain)
                    .accessibilityAddTraits(picked ? .isSelected : [])
                }
            }
            .padding(.horizontal)
        }
        .frame(height: 60 + nameHeight)
    }

    private enum Pick: CaseIterable {
        case people, photos, videos, favorites, dates
    }

    /// With photos under them, those that are on come first: what narrows the
    /// photos is in sight, though the row is wider than the screen.
    private var picks: [Pick] {
        let all = Pick.allCases.filter {
            switch $0 {
            case .people: foldsPeople && hasPeople
            case .favorites: !readsOnly
            case .photos, .videos, .dates: true
            }
        }
        return foldsPeople ? all.filter(isOn) + all.filter { !isOn($0) } : all
    }

    private func isOn(_ pick: Pick) -> Bool {
        switch pick {
        case .people: browseState.filters.personId != nil
        case .photos: browseState.filters.mediaType == "image"
        case .videos: browseState.filters.mediaType == "video"
        case .favorites: browseState.filters.favorite == true
        case .dates: browseState.filters.datesSaid != nil
        }
    }

    private var kinds: some View {
        ScrollViewReader { row in
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) {
                    ForEach(picks, id: \.self) { button($0) }
                }
                .buttonStyle(.plain)
            }
            .contentMargins(.horizontal, 16, for: .scrollContent)
            .onChange(of: picks) { _, now in
                if let first = now.first { withAnimation { row.scrollTo(first, anchor: .leading) } }
            }
        }
    }

    @ViewBuilder
    private func button(_ pick: Pick) -> some View {
        let on = isOn(pick)
        switch pick {
        case .people: who
        case .photos: kind("Photos", icon: "photo", "image", on: on)
        case .videos: kind("Videos", icon: "video", "video", on: on)
        case .favorites:
            Button { change { $0.favorite = on ? nil : true } } label: {
                pill("Favorites", icon: on ? "heart.fill" : "heart", on: on)
            }
            .accessibilityAddTraits(on ? .isSelected : [])
        case .dates: dates
        }
    }

    /// Shows the faces, or puts them away. Whoever is picked is named on it,
    /// and a tap lets go of them, whether or not they're among the faces.
    @ViewBuilder
    private var who: some View {
        if isOn(.people) {
            Button {
                showsPeople = false
                change { $0.personId = nil; $0.personDisplayName = nil }
            } label: {
                pill(browseState.filters.personDisplayName ?? "Person", icon: "person.2", on: true)
            }
            .accessibilityAddTraits(.isSelected)
        } else {
            Button { withAnimation { showsPeople.toggle() } } label: {
                pill("People", icon: "person.2", on: false)
            }
            .accessibilityHint(showsPeople ? "Hides the people" : "Shows the people")
        }
    }

    private func kind(_ name: String, icon: String, _ type: String, on: Bool) -> some View {
        Button { change { $0.mediaType = on ? nil : type } } label: {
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
            .foregroundColor(on ? Theme.onFill : .primary)
            .background(on ? AnyShapeStyle(Theme.fill) : AnyShapeStyle(.quaternary), in: Capsule())
            // The pill is 36 points high; a finger gets 44.
            .frame(minHeight: Theme.minTap)
            .contentShape(Rectangle())
    }

    /// One change to the filters, so the photos are asked for once.
    private func change(_ build: (inout BrowseFilter) -> Void) {
        var filters = browseState.filters
        build(&filters)
        browseState.filters = filters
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
        .solidSheet()
    }
}
