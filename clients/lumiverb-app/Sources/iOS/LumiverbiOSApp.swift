import SwiftUI
import LumiverbKit

@main
struct LumiverbiOSApp: App {
    @StateObject private var appState = iOSAppState()
    /// Light, dark, or the device's own (Settings, Appearance).
    @AppStorage(Appearance.key) private var appearance = Appearance.system

    var body: some Scene {
        WindowGroup {
            Group {
                if appState.isAuthenticated {
                    MainTabView(appState: appState)
                } else {
                    LoginView(appState: appState)
                }
            }
            .tint(Theme.accent)
            .preferredColorScheme(appearance.scheme)
        }
    }
}
