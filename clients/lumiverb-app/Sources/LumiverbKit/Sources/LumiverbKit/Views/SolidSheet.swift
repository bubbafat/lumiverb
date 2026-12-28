import SwiftUI

extension View {
    /// A solid background for a sheet that can stand at less than full height. Goes on the
    /// sheet's content, beside `presentationDetents`.
    ///
    /// The system draws such a sheet as glass, and what's behind it shows through. Over a
    /// photo, the photo then decides how well the sheet reads: a name over a bright part of
    /// one measured 1.3 to 1 against what was behind it, where Apple's guidelines ask 4.5 to 1
    /// for text of that size. At full height the system's sheet is solid already, and so is a
    /// Mac's.
    public func solidSheet() -> some View {
        #if os(iOS)
        presentationBackground(Color(.systemGroupedBackground))
        #else
        self
        #endif
    }
}
