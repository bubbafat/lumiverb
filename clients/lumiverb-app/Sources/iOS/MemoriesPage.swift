import SwiftUI
import LumiverbKit

/// One earlier year's days, in these libraries (nil: every one): what a card
/// in Memories opens (`DaysPage`).
struct MemoryDays: Hashable {
    let year: YearAround
    let libraries: [String]?
}

/// Memories, in Collections: a card for each earlier year with something
/// taken within a week of today's date. It looks in the libraries Photos
/// shows on this iPhone, so one left out of Photos is left out of here too.
///
/// It is a page of its own and not a row above the photos: Photos opens on
/// photos, and what the app gathers for a person sits with their projects,
/// as Google Photos' Collections has it.
struct MemoriesPage: View {
    @ObservedObject var appState: iOSAppState

    /// What is asked for: another day, or other libraries, has other years.
    private struct Week: Hashable {
        let day: String
        /// nil: every library. None: every one is left out of Photos.
        let libraries: [String]?
    }

    @State private var years = Loaded<Week, [YearAround]>()

    private var week: Week {
        Week(day: DateChoice.day(Date()), libraries: PhotosMix.saved().only(of: appState.libraries))
    }

    var body: some View {
        ScrollView {
            WhenLoaded(years, again: { await load() }) {
                ContentUnavailableView(
                    "No memories this week",
                    systemImage: "clock.arrow.circlepath",
                    description: Text("Photos and videos taken within a week of today's date in earlier years show up here.")
                )
                .padding(.top, 60)
            } content: { years in
                VStack(alignment: .leading, spacing: 12) {
                    Text(BuiltInCollection.memories.said)
                        .font(.subheadline)
                        .foregroundColor(.secondary)
                    LazyVGrid(columns: [GridItem(.adaptive(minimum: 150), spacing: 8)], spacing: 8) {
                        ForEach(years) { year in
                            NavigationLink(value: MemoryDays(year: year, libraries: week.libraries)) {
                                card(year)
                            }
                            .buttonStyle(.plain)
                            .accessibilityElement(children: .ignore)
                            .accessibilityLabel("\(year.name), \(year.said)")
                            .accessibilityAddTraits(.isButton)
                        }
                    }
                }
                .padding(8)
            }
        }
        .navigationTitle(BuiltInCollection.memories.name)
        .navigationBarTitleDisplayMode(.inline)
        .task(id: week) { await load() }
        .refreshable { await load() }
    }

    private func card(_ year: YearAround) -> some View {
        Theme.placeholder
            .aspectRatio(1 / 1.3, contentMode: .fit)
            .overlay { AuthenticatedImageView(assetId: year.coverAssetId, client: appState.client, type: .thumbnail) }
            .overlay {
                LinearGradient(colors: [.clear, .black.opacity(0.75)], startPoint: .center, endPoint: .bottom)
            }
            .overlay(alignment: .bottomLeading) {
                VStack(alignment: .leading, spacing: 0) {
                    Text(year.name).font(.headline)
                    Text(year.said).font(.caption)
                }
                .foregroundColor(.white)
                .lineLimit(2)
                .minimumScaleFactor(0.7)
                .padding(10)
            }
            .clipShape(RoundedRectangle(cornerRadius: 16))
            .contentShape(RoundedRectangle(cornerRadius: 16))
    }

    /// The years shown stay until the new answer comes.
    private func load() async {
        guard let client = appState.client else { return }
        let week = week
        years.ask(week)
        if week.libraries == [] { // nothing to ask for
            years.answer([], for: week)
            return
        }
        do {
            years.answer(try await client.yearsAround(week.day, in: week.libraries), for: week)
        } catch {
            if !APIError.isCancellation(error) {
                years.fail("Couldn't load your memories. \(APIError.said(error))", for: week)
            }
        }
    }
}
