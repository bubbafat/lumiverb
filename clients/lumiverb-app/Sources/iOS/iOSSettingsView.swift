import SwiftUI
import LumiverbKit

/// Settings tab: user info, server, light or dark, the pictures kept here,
/// the privacy policy, logout.
struct iOSSettingsView: View {
    @ObservedObject var appState: iOSAppState
    @AppStorage(PictureRoom.key) private var roomMB = PictureRoom.usualMB
    @AppStorage(Appearance.key) private var appearance = Appearance.system
    /// Nil until it's counted.
    @State private var kept: Int?

    var body: some View {
        List {
            Section("Account") {
                if appState.isDemo {
                    DemoNotice()
                    Label(appState.serverURL, systemImage: "server.rack")
                        .font(.caption)
                        .foregroundColor(.secondary)
                } else if let user = appState.currentUser {
                    Label(user.displayName, systemImage: "person.circle.fill")
                    Label(appState.serverURL, systemImage: "server.rack")
                        .font(.caption)
                        .foregroundColor(.secondary)
                }
            }

            Section {
                Picker("Appearance", selection: $appearance) {
                    ForEach(Appearance.allCases) { choice in
                        Text(choice.name).tag(choice)
                    }
                }
            } footer: {
                Text("System follows this iPhone's light or dark setting. A photo you open is always shown on black.")
            }

            Section {
                LabeledContent("Downloaded Pictures") {
                    if let kept {
                        Text(PictureRoom.said(kept)).monospacedDigit()
                    } else {
                        ProgressView()
                    }
                }
                Picker("Keep Up To", selection: $roomMB) {
                    ForEach(PictureRoom.choicesMB, id: \.self) { mb in
                        Text(PictureRoom.said(mb * 1_000_000)).tag(mb)
                    }
                }
                Button("Clear Downloaded Pictures") {
                    iOSAppState.clearDownloads()
                    // Not counted again: the system's own cache tells its
                    // old size for a moment after it's emptied.
                    kept = 0
                }
                .disabled(kept == 0)
            } header: {
                Text("Storage")
            } footer: {
                Text("Kept on this device so they show faster. The ones you haven't seen for longest go first. Signing out clears them all.")
            }

            Section("About") {
                Link("Privacy Policy", destination: privacyPolicyURL)
            }

            Section {
                Button(appState.isDemo ? "Leave the Demo" : "Log Out", role: .destructive) {
                    Task { await appState.logout() }
                }
            }
        }
        .task { await count() }
        .refreshable {
            // Often counted in an instant: the spinner stays long enough to be seen.
            async let seen: Void? = try? Task.sleep(for: .milliseconds(700))
            await count()
            await seen
        }
        .onChange(of: roomMB) { Task { await count(trimming: true) } }
    }

    /// Everything Clear Downloaded Pictures would free, counted off the main
    /// thread; after a lower limit, once it's down to it.
    private func count(trimming: Bool = false) async {
        kept = await Task.detached(priority: .userInitiated) {
            let thumbnails = IOSThumbnailDiskCache()
            if trimming { thumbnails.trimNow() }
            return thumbnails.size() + KeptDownloads.size()
        }.value
    }
}
