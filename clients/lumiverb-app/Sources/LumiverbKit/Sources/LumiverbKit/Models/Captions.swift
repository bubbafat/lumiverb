import Foundation

/// What's drawn over a video, and when: two lines at most.
public struct Caption: Equatable, Sendable {
    public let from: Double
    public let to: Double
    public let lines: [String]
}

/// A transcript as captions.
///
/// Whisper can put half a minute of speech in one entry, which would cover
/// the picture. So an entry that's more than two lines is shown as several
/// captions in turn, each for its share of the entry's time. The transcript
/// itself stays as it is. One that fits is shown as its file has it.
///
/// The web page does the same (`captions.ts`): both are held to
/// `captions.cases.json`, beside it.
public enum Captions {
    private static let line = 42  // characters: what subtitles are held to, for reading at a glance
    private static let lines = 2

    public static func of(_ srt: String?) -> [Caption] {
        var captions: [Caption] = []
        for entry in entries(srt ?? "") {
            var lines = entry.lines.map(plain).filter { !$0.isEmpty }
            guard !lines.isEmpty, entry.to > entry.from else { continue }
            if lines.count > Self.lines || lines.contains(where: { width($0) > line }) {
                lines = wrap(lines.joined(separator: " "))
            }
            let all = Double(lines.reduce(0) { $0 + width($1) })
            var said = 0.0
            for start in stride(from: 0, to: lines.count, by: Self.lines) {
                let some = Array(lines[start..<min(start + Self.lines, lines.count)])
                let from = entry.from + (entry.to - entry.from) * said / all
                said += Double(some.reduce(0) { $0 + width($1) })
                captions.append(Caption(from: from, to: entry.from + (entry.to - entry.from) * said / all, lines: some))
            }
        }
        // In order, whatever the file's: a person's own may not be.
        return captions.enumerated()
            .sorted { ($0.element.from, $0.offset) < ($1.element.from, $1.offset) }
            .map(\.element)
    }

    /// The one to show at a moment: where two overlap, the later.
    static func at(_ seconds: Double, in captions: [Caption]) -> Caption? {
        captions.last { $0.from <= seconds && seconds < $0.to }
    }

    // MARK: - The SRT

    private struct Entry {
        let from: Double
        let to: Double
        let lines: [String]
    }

    /// A number, the times, then what's said, up to a blank line.
    private static func entries(_ srt: String) -> [Entry] {
        let times = /([0-9]{2}):([0-9]{2}):([0-9]{2})[,.]([0-9]{3})\s*-->\s*([0-9]{2}):([0-9]{2}):([0-9]{2})[,.]([0-9]{3})/
        let written = srt.replacingOccurrences(of: "\r\n", with: "\n").components(separatedBy: "\n")
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
        return written.split(separator: "").compactMap { block in
            guard block.count > 2, let t = block[block.startIndex + 1].firstMatch(of: times)?.output else { return nil }
            func seconds(_ h: Substring, _ m: Substring, _ s: Substring, _ ms: Substring) -> Double {
                Double(h)! * 3600 + Double(m)! * 60 + Double(s)! + Double(ms)! / 1000
            }
            return Entry(from: seconds(t.1, t.2, t.3, t.4), to: seconds(t.5, t.6, t.7, t.8), lines: Array(block.dropFirst(2)))
        }
    }

    /// Without what an SRT may carry that isn't said: <i>, <font …>, {\an8}.
    private static func plain(_ line: String) -> String {
        line.replacing(/<\/?[A-Za-z][^<>]*>|\{\\[^{}]*\}/, with: "").trimmingCharacters(in: .whitespaces)
    }

    // MARK: - Lines

    /// Chinese, Japanese and Korean, whose characters take the room of two.
    private static let wide = try! NSRegularExpression(
        pattern: "[\\p{Script=Han}\\p{Script=Hiragana}\\p{Script=Katakana}\\p{Script=Hangul}\\u3000-\\u303f\\uff01-\\uff60]"
    )

    private static func width(_ text: String) -> Int {
        let count = text.unicodeScalars.count
        guard count < text.utf8.count else { return count }  // plain letters
        return count + wide.numberOfMatches(in: text, range: NSRange(text.startIndex..., in: text))
    }

    /// The words, one longer than a line (or a language without spaces) cut where a line ends.
    private static func words(_ text: String) -> [(word: String, joined: Bool)] {
        var out: [(word: String, joined: Bool)] = []
        for word in text.split(whereSeparator: \.isWhitespace) {
            guard width(String(word)) > line else {
                out.append((String(word), false))
                continue
            }
            var part = ""
            var joined = false
            for c in word {
                if !part.isEmpty, width(part + String(c)) > line {
                    out.append((part, joined))
                    part = ""
                    joined = true
                }
                part.append(c)
            }
            out.append((part, joined))
        }
        return out
    }

    private static func fill(_ parts: [(word: String, joined: Bool)], to line: Int) -> [String] {
        var lines: [String] = []
        for (word, joined) in parts {
            if let last = lines.last, case let next = last + (joined ? "" : " ") + word, width(next) <= line {
                lines[lines.count - 1] = next
            } else {
                lines.append(word)
            }
        }
        return lines
    }

    /// Lines of much the same length: as few as there can be, then as short as that many can be.
    private static func wrap(_ text: String) -> [String] {
        let parts = words(text)
        var lines = fill(parts, to: line)
        for shorter in stride(from: line - 1, to: 0, by: -1) {
            let tried = fill(parts, to: shorter)
            if tried.count > lines.count { break }
            lines = tried
        }
        return lines
    }
}

extension AssetDetail {
    /// Something is said in it that can be shown over it.
    public var hasCaptions: Bool { isVideo && transcriptSrt?.contains("-->") == true }
}
