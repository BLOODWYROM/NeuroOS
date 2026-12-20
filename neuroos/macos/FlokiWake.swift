import Foundation

/// Apple replaces the whole transcript on every update. Never concatenate
/// partials, reveal standby speech, or submit a command from an interim result.
struct FlokiWake {
    enum Mode { case standby, addressed, followUp, manual }
    enum Event: Equatable {
        case ignore, idle, listen, preview(String), command(String)
    }
    private(set) var mode: Mode
    init(_ mode: Mode) { self.mode = mode }

    // nil is ordinary speech. An empty string is a request to listen.
    static func command(in text: String) -> String? {
        let prefix = #"^\s*(?:(?:hey[\s,]+)?floki|hey\s+neuro(?:\s*os)?)(?=$|[\s,.:;!?\-–—])[\s,.:;!?\-–—]*"#
        guard let range = text.range(of: prefix, options: [.regularExpression, .caseInsensitive]) else { return nil }
        let tail = String(text[range.upperBound...]).trimmingCharacters(in: .whitespacesAndNewlines)
        if tail.range(of: #"^(?:open (?:it|this|yourself|the panel)|listen(?: to me)?|wake up)[.!?]*$"#,
                      options: [.regularExpression, .caseInsensitive]) != nil { return "" }
        return tail
    }

    mutating func read(_ text: String, final: Bool) -> Event {
        let tail = Self.command(in: text)
        if mode == .standby || mode == .addressed {
            guard tail != nil else { return final ? .idle : .ignore }
            mode = .addressed
        }
        let value = tail ?? text.trimmingCharacters(in: .whitespacesAndNewlines)
        if !final { return .preview(value) }
        if value.isEmpty { return tail != nil && mode != .followUp ? .listen : .idle }
        return .command(value)
    }
}
