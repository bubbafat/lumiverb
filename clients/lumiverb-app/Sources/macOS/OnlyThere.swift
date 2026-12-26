import SwiftUI

/// In the place of a control that works only on the computer Lumiverb is
/// installed on, as the web's OnlyThere: "Add a library" on that computer.
struct OnlyThere: View {
    let what: String

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("\(what) on the computer Lumiverb is installed on.")
                .foregroundColor(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            Link("Help", destination: URL(string: "https://docs.lumiverb.io/network.html#only-on-the-computer-itself")!)
        }
        .font(.callout)
    }
}
