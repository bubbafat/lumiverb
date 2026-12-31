import SwiftUI

/// One photo's or video's backup, as a ring that fills up: blue while it's sent, green once it's safe, yellow paused,
/// red failed, gray waiting. Pressed, it does what its symbol shows. The symbols are there so that nobody has to tell
/// the colors apart.
public struct BackupRing: View {
    let status: BackupStatus
    let press: (BackupStatus.Press) -> Void
    @ScaledMetric(relativeTo: .body) private var size: CGFloat = 30
    /// It grows with the text, but not until it takes the row.
    private var side: CGFloat { min(size, 46) }

    public init(_ status: BackupStatus, press: @escaping (BackupStatus.Press) -> Void) {
        self.status = status
        self.press = press
    }

    public var body: some View {
        if let does = status.press {
            Button { press(does) } label: { ring.finger() }
                .buttonStyle(.plain)
                .accessibilityLabel(status.spoken)
                .accessibilityHint(does.spoken)
        } else {
            ring.finger()
                .accessibilityElement(children: .ignore)
                .accessibilityLabel(status.spoken)
        }
    }

    private var ring: some View {
        ZStack {
            Circle().stroke(.quaternary, lineWidth: 3)
            Circle()
                .trim(from: 0, to: status.share)
                .stroke(status.color, style: StrokeStyle(lineWidth: 3, lineCap: .round))
                .rotationEffect(.degrees(-90))
                .animation(Theme.Motion.standard, value: status.share)
            Image(systemName: status.symbol)
                .font(.system(size: side * 0.4, weight: .bold))
                .foregroundStyle(status.color)
        }
        .frame(width: side, height: side)
    }
}

extension BackupStatus {
    /// How much of the ring is drawn in its color. A failed one's and a finished one's is whole, so the color shows.
    var share: Double {
        switch self {
        case .waiting, .skipped: 0
        case .working(let share), .paused(let share): min(max(share, 0), 1)
        case .failed, .done: 1
        }
    }

    var color: Color {
        switch self {
        case .working: Theme.accent
        case .done: Theme.success
        case .paused: Theme.paused
        case .failed: Theme.error
        case .waiting, .skipped: .secondary
        }
    }

    var symbol: String {
        switch self {
        case .waiting: "arrow.up"
        case .working: "pause.fill"
        case .paused: "play.fill"
        case .failed: "arrow.clockwise"
        case .done: "checkmark"
        case .skipped: "arrow.uturn.backward"
        }
    }

    /// What VoiceOver says of it.
    public var spoken: String {
        switch self {
        case .waiting: "Waiting"
        case .working(let share): "Backing up, \(Int(share * 100)) percent"
        case .paused(let share): "Paused at \(Int(share * 100)) percent"
        case .failed(let why): why.isEmpty ? "Failed" : "Failed: \(why)"
        case .done: "Backed up"
        case .skipped: "Skipped"
        }
    }
}

extension BackupStatus.Press {
    public var spoken: String {
        switch self {
        case .pause: "Pauses it"
        case .resume: "Goes on where it stopped"
        case .retry: "Tries again"
        case .sendNext: "Sends it next"
        case .backUpAfterAll: "Backs it up after all"
        }
    }
}
