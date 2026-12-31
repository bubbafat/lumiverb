import LumiverbKit
import SwiftUI

/// Before this iPhone is set up: what it does, a name for it, and the password again, as it gives lasting access. The
/// server is asked first: while backup can't work there, it says why in place of the form.
struct BackupSetUpView: View {
    @ObservedObject var appState: iOSAppState
    @ObservedObject var backup: BackupState
    @State private var name = UIDevice.current.name
    @State private var password = ""
    @State private var problem: String?
    @State private var link: ErrorLink?
    @State private var isWorking = false
    @State private var isReady = false
    @State private var isChecking = false
    @Environment(\.scenePhase) private var phase

    var body: some View {
        Form {
            Section {
                Text("Copy every photo and video you take to your server, at full quality, whenever Lumiverb is open. Deleting one here never deletes it there.")
                Link("Learn more", destination: URL(string: BackupView.help)!)
            }
            if isReady { form } else if isChecking, problem == nil { ProgressView().frame(maxWidth: .infinity) }
            if let problem {
                Section {
                    ProblemLabel(problem)
                    if let link { Link(link.title, destination: link.url) }
                    if !isReady { Button("Check Again") { Task { await check() } }.disabled(isChecking) }
                }
            }
            if isReady { button }
        }
        .task { await check() }
        // Back from the page where it's turned on.
        .onChange(of: phase) { if phase == .active, !isReady { Task { await check() } } }
    }

    private var form: some View {
        Section {
            TextField("Name", text: $name)
            SecureField("Your Lumiverb password", text: $password)
                .textContentType(.password)
                .onSubmit(setUp)
        } footer: {
            Text("The name is how your server lists this iPhone.")
        }
    }

    private var button: some View {
        Section {
            Button(action: setUp) {
                if isWorking { ProgressView() } else { Text("Set Up Backup") }
            }
            .buttonStyle(.main)
            .disabled(isWorking || password.isEmpty || trimmed.isEmpty)
            .frame(maxWidth: .infinity)
            .listRowBackground(Color.clear)
        }
    }

    private func check() async {
        guard !isChecking, !isReady else { return }
        isChecking = true
        defer { isChecking = false }
        do {
            try await backup.checkSetUp(with: appState)
            (isReady, problem, link) = (true, nil, nil)
        } catch {
            if !Task.isCancelled { failed(error) }
        }
    }

    private var trimmed: String { name.trimmingCharacters(in: .whitespacesAndNewlines) }

    private func setUp() {
        guard !isWorking, !password.isEmpty, !trimmed.isEmpty else { return }
        (isWorking, problem, link) = (true, nil, nil)
        Task {
            defer { isWorking = false }
            do {
                try await backup.setUp(with: appState, name: trimmed, password: password)
                password = ""
            } catch {
                if error as? APIError == .wrongPassword { password = "" }
                failed(error)
            }
        }
    }

    private func failed(_ error: Error) {
        let settings = URL(string: appState.serverURL).map(ErrorLink.phoneBackupSettings(on:))
        switch error as? PhoneSetUp.Problem {
        case .needsHTTPS: say("Backup needs HTTPS, and this iPhone can't reach your server that way yet.", .encryptionHelp)
        case .serverTooOld: say("This server needs an update.", .serverUpdateHelp)
        case .off: say("Backup is off on this server.", settings)
        case .server(let why): say(why, settings)
        case nil: say(APIError.said(error))
        }
    }

    private func say(_ what: String, _ link: ErrorLink? = nil) {
        (problem, self.link) = (what, link)
        AccessibilityNotification.Announcement(what).post()
    }
}
