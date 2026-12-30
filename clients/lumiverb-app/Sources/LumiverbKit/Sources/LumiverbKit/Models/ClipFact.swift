import Foundation

/// Something known of a clip that a list can be narrowed to: its camera,
/// its lens, an exposure setting, the day it was taken, a tag.
///
/// Every viewer draws these from the one list here and narrows with
/// `narrow` (`BrowseState.narrowFromViewer`), so a detail that narrows a
/// search in one app does in the others, and to the same thing. The
/// iPhone's Details once listed them for itself, as text, and nothing in it
/// could be tapped while the Mac's and the web's could. The web has a list
/// of its own to keep in step with this one (`Lightbox.tsx`, `FilterLink`).
///
/// The values are the file's EXIF, as the server read it. Nothing is worked
/// out here and nothing is tidied: a lens with no contacts reads f/0.0, 0mm
/// and dashes for its name, and those are shown, and narrow to the other
/// clips that read the same.
public struct ClipFact: Identifiable, Sendable {
    public enum Kind: String, Sendable {
        case day, kind, camera, lens, exposure, aperture, iso, focalLength, tag
    }

    public let kind: Kind
    /// What it is, where rows have headings: "Camera", "Aperture".
    public let label: String
    /// Its value under that heading: "320", "f/2.8".
    public let value: String
    /// Said with no heading: "ISO 320", "f/2.8".
    public let alone: String
    /// An SF Symbol for it.
    public let symbol: String
    /// Narrows a list to the clips that share it, on top of what is on.
    public let narrow: @Sendable (inout BrowseFilter) -> Void

    public var id: String { kind == .tag ? "tag:\(value)" : kind.rawValue }

    init(
        _ kind: Kind, _ label: String, _ value: String, alone: String? = nil, symbol: String,
        narrow: @escaping @Sendable (inout BrowseFilter) -> Void
    ) {
        self.kind = kind
        self.label = label
        self.value = value
        self.alone = alone ?? value
        self.symbol = symbol
        self.narrow = narrow
    }

    /// One of a clip's tags.
    public static func tag(_ tag: String) -> ClipFact {
        ClipFact(.tag, "Tag", tag, symbol: "tag") { $0.tag = tag }
    }

    /// A shutter speed as photographers write it: "1/125s", "2.0s". Nil
    /// for none. The one place that writes one: a row in a viewer and the
    /// chip of the filter it makes read the same.
    public static func exposureText(us: Int?) -> String? {
        guard let us, us > 0 else { return nil }
        let seconds = Double(us) / 1_000_000.0
        if seconds >= 1 {
            return String(format: "%.1fs", seconds)
        }
        return "1/\(Int((1.0 / seconds).rounded()))s"
    }
}

extension AssetDetail {
    /// What the camera recorded, in the order photographers say it: camera,
    /// lens, shutter, aperture, ISO, focal length.
    public var cameraFacts: [ClipFact] {
        var facts: [ClipFact] = []
        if let camera = cameraDescription, !camera.isEmpty {
            let make = cameraMake, model = cameraModel
            facts.append(ClipFact(.camera, "Camera", camera, symbol: "camera") {
                $0.cameraMake = make
                $0.cameraModel = model
            })
        }
        if let lens = lensModel, !lens.isEmpty {
            facts.append(ClipFact(.lens, "Lens", lens, symbol: "camera.aperture") { $0.lensModel = lens })
        }
        if let exposure = exposureDescription, let us = exposureTimeUs {
            facts.append(ClipFact(.exposure, "Exposure", exposure, symbol: "timer") {
                $0.exposureMinUs = us
                $0.exposureMaxUs = us
            })
        }
        if let aperture {
            facts.append(ClipFact(.aperture, "Aperture", String(format: "f/%.1f", aperture), symbol: "f.circle") {
                $0.apertureMin = aperture
                $0.apertureMax = aperture
            })
        }
        if let iso {
            facts.append(ClipFact(.iso, "ISO", "\(iso)", alone: "ISO \(iso)", symbol: "dial.low") {
                $0.isoMin = iso
                $0.isoMax = iso
            })
        }
        if let focal = focalLength {
            var text = String(format: "%.0fmm", focal)
            // The camera's own figure (EXIF FocalLengthIn35mmFormat), where
            // it wrote one: never worked out here. EXIF has 0 for "unknown".
            if let on35 = focalLength35Mm, on35 > 0, on35.rounded() != focal.rounded() {
                text += String(format: " (%.0fmm eq)", on35)
            }
            facts.append(ClipFact(.focalLength, "Focal Length", text, symbol: "scope") {
                $0.focalLengthMin = focal
                $0.focalLengthMax = focal
            })
        }
        return facts
    }

    /// The day it was taken, where the file says. `value` is the time as the
    /// server gives it: a viewer may say it its own way.
    public var dayFact: ClipFact? {
        guard let takenAt, takenAt.count >= 10 else { return nil }
        let day = String(takenAt.prefix(10))
        return ClipFact(.day, "Taken", takenAt, alone: day, symbol: "calendar") {
            $0.dateFrom = day
            $0.dateTo = day
        }
    }

    /// A photo or a video.
    public var kindFact: ClipFact {
        let type = mediaType
        return ClipFact(.kind, "Type", type, symbol: isVideo ? "video" : "photo") { $0.mediaType = type }
    }
}
