import SwiftUI
import LumiverbKit

/// Settings tab: user info, server, the privacy policy, logout.
struct iOSSettingsView: View {
    @ObservedObject var appState: iOSAppState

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
                Button("Clear Downloaded Pictures") {
                    iOSAppState.clearDownloads()
                }
            } header: {
                Text("Storage")
            } footer: {
                Text("Kept on this device so they show faster. Signing out clears them too.")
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
    }
}
