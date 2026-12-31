import SwiftUI
import LumiverbKit

@main
struct LumiverbiOSApp: App {
    @StateObject private var appState = iOSAppState()
    @StateObject private var backup = BackupState()
    @Environment(\.scenePhase) private var scenePhase
    /// Light, dark, or the device's own (Settings, Appearance).
    @AppStorage(Appearance.key) private var appearance = Appearance.system

    var body: some Scene {
        WindowGroup {
            ZStack {
                if appState.isAuthenticated {
                    MainTabView(appState: appState, backup: backup)
                        .transition(.identity)
                } else if !appState.isOpeningLastSession {
                    LoginView(appState: appState)
                        .transition(.identity)
                }
                // Over them while the saved session opens, so neither is
                // drawn on a guess. It fades away from what turned out true.
                if appState.isOpeningLastSession {
                    OpeningView(appState: appState)
                        .transition(.opacity)
                        .zIndex(1)
                }
            }
            .animation(Theme.Motion.standard, value: appState.isOpeningLastSession)
            .tint(Theme.accent)
            .preferredColorScheme(appearance.scheme)
            // Whoever is signed in, or nobody: the phone has a key of its own.
            .onChange(of: scenePhase, initial: true) {
                switch scenePhase {
                case .active: backup.open()
                case .background: backup.close()
                default: break
                }
            }
        }
    }
}
