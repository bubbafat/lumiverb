import SwiftUI

/// A row of a grid, by its day and its first item; without one, the day's name.
struct GridRowID: Hashable {
    /// YYYY-MM-DD; "" for those with no date.
    let day: String
    let item: AnyHashable?
    /// How much of its day comes before it. Not part of which row it is.
    var part: Double = 0

    /// What's above the first row.
    static var header: Self { GridRowID(day: "header", item: nil) }

    static func == (a: Self, b: Self) -> Bool { a.day == b.day && a.item == b.item }
    func hash(into hasher: inout Hasher) {
        hasher.combine(day)
        hasher.combine(item)
    }
}

/// Where a grid is, and where its handle was put. The grid itself doesn't watch
/// it: it would draw itself again with each row that goes by.
@MainActor final class GridPlace: ObservableObject {
    @Published private(set) var top: GridRowID?
    /// Goes up with each row scrolled past.
    @Published private(set) var moves = 0
    /// Where the handle was put, until the list is there: a point, or (nil in
    /// it) all the way up.
    @Published var wanted: DaysRail.Point??
    var isListingOn = false

    func scrolled(to row: GridRowID?) {
        guard row != top else { return }
        if top != nil { moves += 1 }
        top = row
    }

    func jumped(to row: GridRowID) { top = row }
}

private struct IsRushingKey: EnvironmentKey {
    static var defaultValue: Bool { false }
}

extension EnvironmentValues {
    /// The photos go by faster than anyone looks at them.
    var isRushing: Bool {
        get { self[IsRushingKey.self] }
        set { self[IsRushingKey.self] = newValue }
    }
}

#if os(iOS)

/// The handle at a long list's edge, to jump through the years. It comes with
/// scrolling and leaves a moment after; while it's held, it says the day and
/// shows where the years are. VoiceOver has it all the time, a month at a time.
struct JumpHandle: View {
    let rail: DaysRail
    @ObservedObject var place: GridPlace
    /// Scroll there; nil: all the way up.
    let go: (DaysRail.Point?) -> Void
    let hold: (Bool) -> Void

    @Environment(\.accessibilityVoiceOverEnabled) private var voiceOver
    @GestureState private var isHeld = false
    /// Where the finger has it, from 0 to 1.
    @State private var held: Double?
    /// From the handle's top to the finger.
    @State private var grip: CGFloat = 0
    @State private var isShown = false
    @ScaledMetric(relativeTo: .caption) private var yearHeight = 26.0

    private static let height: CGFloat = 56

    /// Where the list is, or is going.
    private var point: DaysRail.Point {
        if let held { return rail.point(at: held) }
        if let wanted = place.wanted { return wanted ?? rail.point(at: 0) }
        guard let top = place.top, top != .header else { return rail.point(at: 0) }
        return DaysRail.Point(day: top.day, part: top.part)
    }

    private var isVisible: Bool { isShown || isHeld || held != nil || place.wanted != nil || voiceOver }

    var body: some View {
        GeometryReader { geo in
            let room = max(geo.size.height - Self.height, 1)
            let at = (held ?? rail.place(of: point)) * room
            ZStack(alignment: .topTrailing) {
                if held != nil {
                    ForEach(years(in: room, besides: at), id: \.year) { year in
                        label(year.year, font: .caption.weight(.semibold))
                            .frame(height: yearHeight)
                            .offset(y: year.place * room + (Self.height - yearHeight) / 2)
                    }
                }
                if held != nil || place.wanted != nil {
                    HStack(spacing: 8) {
                        if place.wanted != nil { ProgressView().controlSize(.small) }
                        Text(point.day.isEmpty ? "Unknown date" : shortDay(point.day))
                    }
                    .modifier(Said(font: .headline))
                    .frame(height: Self.height)
                    .offset(y: at)
                }
                handle
                    .offset(y: at)
                    .gesture(drag(room: room))
            }
            .dynamicTypeSize(...DynamicTypeSize.accessibility2)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topTrailing)
        }
        .coordinateSpace(.named("rail"))
        .opacity(isVisible ? 1 : 0)
        .animation(.easeOut(duration: 0.25), value: isVisible)
        .sensoryFeedback(.selection, trigger: held.map { _ in point.day.prefix(4) }) { $0 != nil && $1 != nil }
        .onChange(of: isHeld) {
            hold(isHeld)
            if !isHeld { held = nil }
        }
        .task(id: "\(place.moves) \(isHeld)") {
            guard place.moves > 0 || isShown else { return }
            isShown = true
            try? await Task.sleep(for: .seconds(2))
            if !Task.isCancelled { isShown = false }
        }
    }

    private var handle: some View {
        VStack(spacing: 10) {
            Image(systemName: "chevron.up")
            Image(systemName: "chevron.down")
        }
        .font(.system(size: 13, weight: .bold))
        .foregroundStyle(.primary)
        .frame(width: 30, height: Self.height)
        .background(.thickMaterial, in: Capsule())
        .shadow(color: .black.opacity(0.3), radius: 3)
        .padding(.leading, 14) // for a thumb
        .padding(.trailing, 4)
        .contentShape(Rectangle())
        .accessibilityElement()
        .accessibilityLabel("Date")
        .accessibilityValue(point.day.isEmpty ? "Unknown date" : shortDay(point.day, style: .long))
        .accessibilityAdjustableAction { way in
            let step = way == .decrement ? 1 : -1
            if let day = rail.month(after: point.day, by: step) { go(DaysRail.Point(day: day)) }
        }
    }

    private func label(_ words: String, font: Font) -> some View {
        Text(words).modifier(Said(font: font))
    }

    /// Words beside the handle, clear of the thumb.
    private struct Said: ViewModifier {
        let font: Font
        func body(content: Content) -> some View {
            content
                .font(font.monospacedDigit())
                .lineLimit(1)
                .padding(.horizontal, 12)
                .padding(.vertical, 5)
                .background(.thickMaterial, in: Capsule())
                .shadow(color: .black.opacity(0.3), radius: 3)
                .padding(.trailing, 56)
                .accessibilityHidden(true)
        }
    }

    private func drag(room: CGFloat) -> some Gesture {
        DragGesture(minimumDistance: 0, coordinateSpace: .named("rail"))
            .updating($isHeld) { _, isHeld, _ in isHeld = true }
            .onChanged { finger in
                if held == nil { grip = finger.startLocation.y - rail.place(of: point) * room }
                let to = min(max((finger.location.y - grip) / room, 0), 1)
                guard to != held else { return }
                held = to
                go(to == 0 ? nil : rail.point(at: to))
            }
    }

    /// Those that have room, the oldest and then from the latest; none behind
    /// the day that's said beside the handle.
    private func years(in room: CGFloat, besides at: CGFloat) -> [(year: String, place: Double)] {
        let years = rail.years
        var shown = years.suffix(1)
        for year in years.dropLast() {
            let isClear = [shown.first, shown.dropFirst().last].allSatisfy { other in
                other.map { abs(year.place - $0.place) * room >= yearHeight + 2 } ?? true
            }
            if isClear { shown.append(year) }
        }
        return shown.filter { abs($0.place * room - at) >= yearHeight + 4 }
    }
}

#endif
