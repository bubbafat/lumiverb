import Foundation

/// What VoiceOver says of a photo or a video, wherever one is shown: what it
/// is, a video's length, when it was taken, and what's known to be in it.
/// "Photo, December 28, 2026 at 4:00 PM, A garden path with roses".
public func spokenPhoto(isVideo: Bool, seconds: Double? = nil, taken: String? = nil, about: String? = nil) -> String {
    var said = [isVideo ? "Video" : "Photo"]
    if isVideo, let seconds { said.append(clipLength(seconds)) }
    if let when = taken.flatMap({ takenAtText($0, date: .long, time: .short) }) { said.append(when) }
    if let about, !about.isEmpty { said.append(about) }
    return said.joined(separator: ", ")
}
