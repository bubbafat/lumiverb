import LumiverbKit
import SwiftUI

/// Settings › Backup: the one switch, what's safe and what's only on this iPhone, what to back up, and each file's
/// ring.
struct BackupView: View {
    @ObservedObject var appState: iOSAppState
    @ObservedObject var backup: BackupState
    @State private var asksToRemove = false

    static let help = "https://docs.lumiverb.io/phone-backup.html"

    var body: some View {
        Group {
            if let setup = backup.setup { list(setup) } else { BackupSetUpView(appState: appState, backup: backup) }
        }
        .navigationTitle("Backup")
        .navigationBarTitleDisplayMode(.inline)
        // Left alone, the screen goes dark and the app stops sending: not while someone watches it send.
        .onChange(of: backup.isSending, initial: true) {
            UIApplication.shared.isIdleTimerDisabled = backup.isSending
        }
        .onDisappear { UIApplication.shared.isIdleTimerDisabled = false }
    }

    private func list(_ setup: BackupSetup) -> some View {
        List {
            Section {
                Toggle("Back Up This iPhone", isOn: has(\.isOn))
                if setup.isOn, backup.hasCounts { BackupCounts(backup: backup) }
            } footer: {
                Text(setup.isOn ? whenItSends : "Nothing is sent. What's on your server stays there.")
            }

            if let trouble = backup.trouble, setup.isOn {
                Section { TroubleRow(trouble: trouble) { Task { await backup.remove(with: appState) } } }
            }

            Section {
                Toggle(isOn: has(\.kinds.photos)) { Counted("Photos", count(\.photos, isOn: setup.kinds.photos)) }
                // With Photos off it's off too, and comes back as it was.
                Toggle(isOn: Binding(get: { setup.kinds.livePhotosOn }, set: { on in backup.change { $0.kinds.livePhotos = on } })) {
                    WithInfo("Live Photos", count(\.livePhotos, isOn: setup.kinds.livePhotosOn), says: "When this is off, only the still picture is backed up. The moving part and its sound stay on your iPhone.",
                             help: "\(Self.help)#live-photos")
                }
                .disabled(!setup.kinds.photos)
                Toggle(isOn: has(\.kinds.videos)) { Counted("Videos", count(\.videos, isOn: setup.kinds.videos)) }
                Toggle(isOn: has(\.kinds.screenshots)) {
                    WithInfo("Screenshots", count(\.screenshots, isOn: setup.kinds.screenshots), says: "Includes screen recordings.",
                             help: "\(Self.help)#what-is-backed-up")
                }
            } header: {
                Text("What to Back Up")
            } footer: {
                Text("Always the originals, at full quality.")
            }

            Section {
                Toggle("Use Cellular Data", isOn: has(\.usesMobileData))
                DisclosureGroup("Advanced") {
                    Stepper(value: Binding(get: { setup.atOnce }, set: backup.send(atOnce:)), in: BackupSetup.atOnceChoices) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("Uploads at Once: \(setup.atOnce)").monospacedDigit()
                            Text("Videos always go one at a time.").font(.footnote).foregroundStyle(.secondary)
                        }
                    }
                    if backup.goesOnClosed {
                        Stepper(value: Binding(get: { setup.videosWhenClosed }, set: backup.send(videosWhenClosed:)),
                                in: BackupSetup.atOnceChoices) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("Videos When Closed: \(setup.videosWhenClosed)").monospacedDigit()
                                Text("iOS gets this many at a time, and more if they're short.")
                                    .font(.footnote).foregroundStyle(.secondary)
                            }
                        }
                    }
                }
            }

            if setup.isOn, !backup.rows.isEmpty {
                Section {
                    ForEach(backup.rows) { BackupRowView(row: $0, backup: backup) }
                } header: {
                    Text("Not Backed Up Yet")
                } footer: {
                    if backup.photosLeft + backup.videosLeft > backup.rows.count {
                        Text("The first \(backup.rows.count) are shown.")
                    }
                }
            }

            if setup.isOn, !backup.skipped.isEmpty {
                Section("Skipped (\(backup.skipped.count.formatted()))") {
                    ForEach(backup.skipped) { BackupRowView(row: $0, backup: backup) }
                }
            }

            Section {
                LabeledContent("Server", value: setup.server.host ?? setup.server.absoluteString)
                if let name = backup.libraryName { LabeledContent("Library", value: name) }
                Button("Disconnect Backup", role: .destructive) { asksToRemove = true }
            }
        }
        .confirmationDialog("Disconnect backup?", isPresented: $asksToRemove, titleVisibility: .visible) {
            Button("Disconnect", role: .destructive) { Task { await backup.remove(with: appState) } }
        } message: {
            Text("Photos already on your server stay there, and nothing on this iPhone is deleted. You can set it up again with your password.")
        }
    }

    private var whenItSends: String {
        guard backup.goesOnClosed else { return "Photos are sent while Lumiverb is open." }
        var now = "Backup goes on after you close Lumiverb, when iOS allows it."
        if let limit = backup.closedLimit {
            now += " Files over \(limit.formatted(.byteCount(style: .file))) wait until you open it."
        }
        if let problem = backup.whileClosed?.problem { return "\(now) Last time it couldn't: \(problem)" }
        guard let at = backup.whileClosed?.sentAt else { return now }
        return "\(now) Last time: \(at.formatted(.relative(presentation: .named)))."
    }

    /// How many of a kind aren't backed up yet.
    private func count(_ kind: KeyPath<BackupKindCounts, Int>, isOn: Bool) -> Int? {
        (isOn ? backup.left : backup.leftIfOn)?[keyPath: kind]
    }

    private func has(_ what: WritableKeyPath<BackupSetup, Bool>) -> Binding<Bool> {
        Binding(get: { backup.setup?[keyPath: what] ?? false }, set: { on in backup.change { $0[keyPath: what] = on } })
    }
}

/// "212 of 230 backed up", and what's only on this phone.
private struct BackupCounts: View {
    @ObservedObject var backup: BackupState

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if backup.isLooking {
                Text("Checking what's backed up…").foregroundStyle(.secondary)
            } else if backup.wanted > 0 {
                Text("\(backup.safe.formatted()) of \(backup.wanted.formatted()) backed up")
                    .monospacedDigit()
                ProgressView(value: Double(backup.safe), total: Double(backup.wanted))
                    .accessibilityHidden(true)
                if let left {
                    Text("Only on this iPhone: \(left). Don't delete \(backup.photosLeft + backup.videosLeft == 1 ? "it" : "them") yet.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
            }
        }
        .padding(.vertical, 2)
    }

    private var left: String? {
        let said = [Self.count(backup.photosLeft, "photo"), Self.count(backup.videosLeft, "video")].compactMap { $0 }
        return said.isEmpty ? nil : said.joined(separator: " and ")
    }

    private static func count(_ n: Int, _ what: String) -> String? {
        n == 0 ? nil : "\(n.formatted()) \(what)\(n == 1 ? "" : "s")"
    }
}

/// Why nothing is going now: a sentence, then what to do about it.
private struct TroubleRow: View {
    let trouble: BackupState.Trouble
    let setUpAgain: () -> Void

    var body: some View {
        switch trouble {
        case .waitingForWiFi:
            Label("Waiting for Wi-Fi", systemImage: "wifi")
        case .unreachable:
            ProblemLabel("Can't reach your server. Retrying…")
            Link("Help", destination: URL(string: "\(BackupView.help)#if-nothing-is-sent")!)
        case .noPhotoAccess:
            ProblemLabel("Lumiverb needs access to all your photos.")
            Link("Open Settings", destination: URL(string: UIApplication.openSettingsURLString)!)
        case .setUpAgain:
            ProblemLabel("Your server no longer knows this iPhone.")
            Button("Set Up Again", action: setUpAgain)
        case .server(let why):
            ProblemLabel(why)
        }
    }
}

private struct BackupRowView: View {
    let row: BackupState.Row
    let backup: BackupState
    /// Asked of Photos only for the rows on the screen: it takes some 4 ms each.
    @State private var name: String?

    var body: some View {
        HStack(spacing: 12) {
            PhoneThumbnail(id: row.id)
            VStack(alignment: .leading, spacing: 2) {
                Text(name ?? " ")
                    .nameLines()
                    .truncationMode(.middle)
                DottedLine([row.item.takenAt?.formatted(date: .abbreviated, time: .omitted), detail])
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                    .monospacedDigit()
            }
            Spacer(minLength: 0)
            if row.status.canSkip {
                Button { backup.skip(row.id) } label: {
                    Image(systemName: "xmark").font(.footnote.weight(.semibold)).foregroundStyle(.secondary).finger()
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Skip")
                .accessibilityHint("Leaves it out of the backup")
            }
            BackupRing(row.status) { backup.press($0, on: row.id) }
        }
        .task(id: row.id) {
            let id = row.id
            name = await Task.detached { PhonePhotos.name(id) }.value ?? (row.item.isVideo ? "Video" : "Photo")
        }
    }

    /// Nothing for one that waits: most do, the list is called "Not Backed Up Yet", and its ring says it.
    private var detail: String? {
        switch row.status {
        case .working(let share) where share >= 1: "Verifying"
        case .working(let share): "\(Int(share * 100))%"
        case .paused(let share): share > 0 ? "Paused, \(Int(share * 100))%" : "Paused"
        case .failed(let why): why.isEmpty ? "Failed" : why
        case .waiting: nil
        case .done: "Backed up"
        case .skipped: "Not backed up"
        }
    }
}

/// "Videos (12)": a switch's name, and how many of them aren't backed up yet.
private struct Counted: View {
    let name: String
    let count: Int?

    init(_ name: String, _ count: Int?) { (self.name, self.count) = (name, count) }

    var body: some View {
        if let count {
            Text("\(name) \(Text("(\(count.formatted()))").foregroundStyle(.secondary))").monospacedDigit()
        } else {
            Text(name)
        }
    }
}

/// The same with an (i) that explains it.
private struct WithInfo: View {
    let name: String
    let count: Int?
    let says: String
    let help: String
    @State private var shows = false

    init(_ name: String, _ count: Int?, says: String, help: String) {
        (self.name, self.count, self.says, self.help) = (name, count, says, help)
    }

    var body: some View {
        HStack(spacing: 0) {
            Counted(name, count)
            Button { shows = true } label: {
                Image(systemName: "info.circle").foregroundStyle(Theme.accent).finger()
            }
            .buttonStyle(.plain)
            // A finger tall by itself: the row isn't to grow for it.
            .padding(.vertical, -7)
            .accessibilityLabel("About \(name)")
            .popover(isPresented: $shows) {
                VStack(alignment: .leading, spacing: 10) {
                    Text(says).fixedSize(horizontal: false, vertical: true)
                    Link("Learn more", destination: URL(string: help)!)
                }
                .font(.callout)
                .padding()
                .frame(idealWidth: 280)
                .presentationCompactAdaptation(.popover)
            }
        }
    }
}
