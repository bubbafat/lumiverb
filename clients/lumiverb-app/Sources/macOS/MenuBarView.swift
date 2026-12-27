import SwiftUI
import LumiverbKit

struct MenuBarView: View {
    @ObservedObject var appState: AppState
    var openBrowseWindow: (() -> Void)?

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if appState.isAuthenticated {
                authenticatedView
            } else {
                unauthenticatedView
            }
        }
        .padding()
        .frame(width: 300)
        // The app's one session restore: the browse window opens from
        // here, and uses the session this makes.
        .task {
            if !appState.serverURL.isEmpty && !appState.isAuthenticated {
                appState.configure(serverURL: appState.serverURL)
                await appState.tryRestoreSession()
            } else {
                await appState.checkVersions()
            }
        }
        // The server's processing (admins): read when the menu opens, and every 30 seconds while
        // something is paused, so a pause that ends by itself is seen to.
        .onAppear {
            Task { await appState.refreshProcessing() }
            Task { await appState.refreshLibraries() }
        }
        .task(id: appState.currentUser?.userId) {
            await appState.refreshProcessing()
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(30))
                if appState.processing?.anyPaused == true {
                    await appState.refreshProcessing()
                }
            }
        }
    }

    // MARK: - Authenticated

    @ViewBuilder
    private var authenticatedView: some View {
        HStack {
            Image(systemName: "checkmark.circle.fill")
                .foregroundColor(.green)
            Text("Connected")
                .font(.headline)
        }

        if let user = appState.currentUser {
            Text(user.displayName)
                .font(.caption)
                .foregroundColor(.secondary)
        }

        // Favorites: only render the section if the user has actually
        // favorited something. The previous design always listed every
        // library here as static dead text — visually noisy and didn't
        // scale past a handful of libraries. Favoriting is opt-in via the
        // sidebar context menu.
        let favorites = appState.favoriteLibraries
        if !favorites.isEmpty {
            Divider()
            ForEach(favorites) { lib in
                Button {
                    // Open the browse window scoped to this library.
                    // BrowseWindow consumes pendingSelectedLibraryId on
                    // appear / onChange and clears it.
                    appState.pendingSelectedLibraryId = lib.libraryId
                    openBrowseWindow?()
                } label: {
                    Label(lib.name, systemImage: "star.fill")
                }
            }
        }

        if ProcessingPause.canPause(appState.currentUser) {
            Divider()
            processingSection
        }

        Divider()

        Button("Open Lumiverb") {
            openBrowseWindow?()
        }
        .keyboardShortcut("o")

        Divider()

        Button("Log Out") {
            Task { await appState.logout() }
        }

        SettingsLink {
            Text("Settings...")
        }

        Divider()

        Button("Quit Lumiverb") {
            NSApplication.shared.terminate(nil)
        }
        .keyboardShortcut("q")
    }

    // MARK: - Pausing the server's processing (admins)

    /// "I need you to pause for 2 hours" (Robert): everything the server does, paused until
    /// someone resumes it or for a while, then on again by itself, as in Google Drive. The server
    /// keeps the time, so it resumes even if this Mac sleeps or the app quits.
    @ViewBuilder
    private var processingSection: some View {
        VStack(alignment: .leading, spacing: 4) {
            // These lines wrap: with two kinds of work paused, the line names both ends and is wider
            // than the menu, and a cut-off line hid the second end ("AI and vid…", seen on screen).
            if let status = appState.processing {
                Text(status.line(readAt: appState.processingReadAt))
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityLabel("Processing: \(status.line(readAt: appState.processingReadAt))")
                if let stays = status.staysPausedLine {
                    Text(stays)
                        .font(.caption)
                        .foregroundColor(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            } else if appState.processingError == nil {
                Text("Processing: reading…")
                    .foregroundColor(.secondary)
            }
            if let error = appState.processingError {
                Text(error)
                    .font(.caption)
                    .foregroundColor(.red)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }

        let computer = ProcessingPause.computerName(serverURL: appState.serverURL)
        if appState.processing?.timedPauses == true {
            Button("Pause \(computer) for 2 hours") {
                Task { await appState.pauseProcessing(minutes: ProcessingPause.usualMinutes) }
            }

            // Robert's menu (Dec 22): all of it, or a kind of work, each for the same choices.
            Menu("Pause…") {
                if let status = appState.processing, status.pauseGroups {
                    ForEach(ProcessingPause.Target.allCases, id: \.self) { target in
                        Menu(target.label(gpuHere: status.gpuHere)) {
                            pauseChoices(target)
                        }
                    }
                } else {
                    pauseChoices(.all)  // a server from before the groups: everything, as before
                }
            }
            .fixedSize()
        } else if appState.processing != nil {
            // A server from before timed pauses would ignore how long and pause until someone
            // resumes it, so that's the only choice offered, named as what it does.
            Button("Pause \(computer) until I resume") {
                Task { await appState.pauseProcessing(minutes: ProcessingPause.forever) }
            }
            Text("Pausing for a while needs a newer Lumiverb on the server.")
                .font(.caption)
                .foregroundColor(.secondary)
        }

        if appState.processing?.anyPaused == true {
            // Everything, what was paused on its own and the groups too (Robert: "Resume All").
            Button("Resume All") {
                Task { await appState.resumeProcessing() }
            }
        }
    }

    /// How long to pause `target` for: an hour, two, until 8 in the morning, until I resume.
    @ViewBuilder
    private func pauseChoices(_ target: ProcessingPause.Target) -> some View {
        ForEach(ProcessingPause.choices(), id: \.label) { choice in
            Button(choice.label) {
                // How long, from when it's clicked: the menu may have been open a while.
                if let minutes = choice.minutes(at: Date()) {
                    Task { await appState.pauseProcessing(minutes: minutes, target: target) }
                } else {
                    appState.processingError = "That time has passed. Choose again."
                }
            }
        }
    }

    // MARK: - Unauthenticated

    @ViewBuilder
    private var unauthenticatedView: some View {
        if appState.serverURL.isEmpty {
            Text("Not configured")
                .font(.headline)
            Text("Open Settings to configure your server URL.")
                .font(.caption)
                .foregroundColor(.secondary)
        } else if appState.isConnecting {
            HStack {
                ProgressView()
                    .controlSize(.small)
                Text("Connecting...")
            }
        } else {
            HStack {
                Image(systemName: "xmark.circle.fill")
                    .foregroundColor(.red)
                Text("Not connected")
                    .font(.headline)
            }

            if let error = appState.connectionError {
                Text(error)
                    .font(.caption)
                    .foregroundColor(.red)
                    .textSelection(.enabled)
                HStack {
                    Button("Copy Error") {
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(error, forType: .string)
                    }
                    .controlSize(.small)
                    ForEach(appState.connectionLinks) { link in
                        Link(link.title, destination: link.url)
                    }
                    .font(.caption)
                }
            }
        }

        Divider()

        SettingsLink {
            Text("Settings...")
        }

        Divider()

        Button("Quit Lumiverb") {
            NSApplication.shared.terminate(nil)
        }
        .keyboardShortcut("q")
    }
}
