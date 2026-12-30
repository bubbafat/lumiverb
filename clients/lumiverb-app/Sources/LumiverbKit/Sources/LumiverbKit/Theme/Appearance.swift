import SwiftUI

/// Light or dark: the device's choice unless the person picked one in
/// Settings. Kept on the device (`key`), so it's there before anyone signs in.
public enum Appearance: String, CaseIterable, Identifiable, Sendable {
    case system, light, dark

    /// Where the choice is kept.
    public static let key = "appearance"

    public var id: String { rawValue }

    public var name: String {
        switch self {
        case .system: return "System"
        case .light: return "Light"
        case .dark: return "Dark"
        }
    }

    /// Nil follows the device.
    public var scheme: ColorScheme? {
        switch self {
        case .system: return nil
        case .light: return .light
        case .dark: return .dark
        }
    }
}
