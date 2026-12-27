import Foundation

// A wake word by itself reveals the window. A trailing instruction is captured
// from the same phrase, while ambient speech before a wake word is ignored.
func wakeCommand(_ text: String) -> String? {
    let pattern = #"^\s*(?:hey[\s,]+)?floki\b[\s,.:!?-]*"#
    guard let range = text.range(of: pattern, options: [.regularExpression, .caseInsensitive]) else {
        return nil
    }
    return String(text[range.upperBound...]).trimmingCharacters(in: .whitespacesAndNewlines)
}

// Emergency commands are recognized from partial transcripts, without waiting
// for end-of-speech. During active work, accept a fresh wake phrase even after
// earlier words in the recognizer's running transcript.
func stopWake(_ text:String, active:Bool = false) -> Bool {
    let start = active ? #"(?i)\b(?:hey[\s,]+)?floki[\s,.:!-]+"# : #"(?i)^\s*(?:hey[\s,]+)?floki[\s,.:!-]+"#
    return text.range(of:start + #"(?:stop|cancel|decline)(?:\s+(?:everything|all tasks|current task|action))?[\s.!?,]*$"#,options:.regularExpression) != nil
}

func speechWithoutWakeWord(_ text:String) -> String {
    // Do not feed an audible wake word back into the always-on microphone.
    text.replacingOccurrences(of:#"(?i)\bfloki\b"#,with:"the wake word",options:.regularExpression)
}

func newVoiceID() -> String { UUID().uuidString.replacingOccurrences(of:"-",with:"").lowercased() }

// Yield to voice/UI callbacks between bounded, complete input pairs.
func postInBatches<T>(_ values:[T],batchSize:Int,canContinue:@escaping ()->Bool,
                      post:@escaping (T)->Void,completion:@escaping (Bool)->Void) {
    precondition(batchSize > 0)
    var offset=0
    func next() {
        guard canContinue() else { completion(false); return }
        let end=min(offset+batchSize,values.count)
        for value in values[offset..<end] { post(value) }
        offset=end
        if offset == values.count { completion(true); return }
        DispatchQueue.main.asyncAfter(deadline:.now()+0.005) { next() }
    }
    next()
}

enum LocalError: LocalizedError {
    case invalid, failed(String), uncertain
    var errorDescription: String? {
        switch self {
        case .invalid: return "Floki is unavailable or returned an invalid response."
        case .failed(let message): return message
        case .uncertain: return "Request outcome unknown. Check task status before retrying."
        }
    }
}

typealias JSON = [String: Any]

// The desktop app uses exactly the same loopback origin, CSRF and approval API
// as the dashboard. No cookies, remote endpoints, proxy or redirects.
final class LocalAPI: NSObject, URLSessionTaskDelegate {
    private let origin = "http://127.0.0.1:8765"
    private var token: String?
    private lazy var session: URLSession = {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.connectionProxyDictionary = [:]
        configuration.httpShouldSetCookies = false
        configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
        configuration.timeoutIntervalForRequest = 6
        return URLSession(configuration: configuration, delegate: self, delegateQueue: nil)
    }()
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }

    private func send(_ path: String, body: JSON? = nil, authenticated: Bool = true,
                      completion: @escaping (Result<Data, Error>) -> Void) {
        guard path.hasPrefix("/"), let url = URL(string: origin + path),
              url.host == "127.0.0.1", url.port == 8765 else {
            completion(.failure(LocalError.invalid)); return
        }
        var request = URLRequest(url: url)
        if path == "/api/work/mac-plan" { request.timeoutInterval = 170 }
        request.setValue(origin, forHTTPHeaderField: "Origin")
        if authenticated { request.setValue(token, forHTTPHeaderField: "X-NeuroOS-Token") }
        if let body = body {
            request.httpMethod = "POST"
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            do { request.httpBody = try JSONSerialization.data(withJSONObject: body) }
            catch { completion(.failure(error)); return }
        }
        session.dataTask(with: request) { data, response, error in
            DispatchQueue.main.async {
                guard let response = response as? HTTPURLResponse, let data = data, error == nil else {
                    completion(.failure(body == nil ? LocalError.invalid : LocalError.uncertain)); return
                }
                if response.statusCode == 403 { self.token = nil }
                if !(200...299).contains(response.statusCode) {
                    let parsed = (try? JSONSerialization.jsonObject(with: data)) as? JSON
                    completion(.failure(LocalError.failed(parsed?["error"] as? String ?? "Floki request failed (HTTP \(response.statusCode)).")))
                    return
                }
                guard data.count <= 6_000_000 else { completion(.failure(LocalError.invalid)); return }
                completion(.success(data))
            }
        }.resume()
    }

    func data(_ path: String, body: JSON? = nil, completion: @escaping (Result<Data, Error>) -> Void) {
        if token != nil { send(path, body: body, completion: completion); return }
        send("/", authenticated: false) { result in
            switch result {
            case .failure(let error): completion(.failure(error))
            case .success(let html):
                let text = String(decoding: html, as: UTF8.self)
                let pattern = #"name="neuroos-token" content="[A-Za-z0-9_-]{43}""#
                guard text.contains("<title>Floki "), let range = text.range(of: pattern, options: .regularExpression) else {
                    completion(.failure(LocalError.invalid)); return
                }
                self.token = String(text[range]).components(separatedBy: "\"")[3]
                self.send(path, body: body, completion: completion)
            }
        }
    }

    func json(_ path: String, body: JSON? = nil, completion: @escaping (Result<JSON, Error>) -> Void) {
        data(path, body: body) { result in
            completion(result.flatMap { value in
                do {
                    guard let object = try JSONSerialization.jsonObject(with: value) as? JSON else {
                        throw LocalError.invalid
                    }
                    return .success(object)
                } catch { return .failure(error) }
            })
        }
    }
}

func validJob(_ value: String) -> Bool {
    value.range(of: #"^[0-9a-f]{32}$"#, options: .regularExpression) != nil && value.count == 32
}

func coreTests() {
    precondition(wakeCommand("Floki!") == "")
    precondition(wakeCommand("Hey, FLOKI calculate 6 * 7") == "calculate 6 * 7")
    precondition(wakeCommand("Floki, open Wikipedia.") == "open Wikipedia.")
    precondition(wakeCommand("flocking") == nil && wakeCommand("superfloki") == nil)
    precondition(wakeCommand("we were talking about Floki") == nil)
    precondition(validJob(String(repeating: "a", count: 32)) && !validJob("../jobs"))
    precondition(stopWake("Floki stop") && stopWake("Hey, FLOKI, cancel everything!"))
    precondition(stopWake("Open Notes. Floki stop",active:true))
    precondition(!stopWake("Open Notes. Floki stop") && !stopWake("Floki stop playing music"))
    precondition(!stopWake("flocking stop") && !stopWake("Floki approve cedar moon pine"))
    precondition(!stopWake(speechWithoutWakeWord("Floki stop"),active:true))
    precondition(validJob(newVoiceID()))
    var posted:[Int]=[], finished=false
    postInBatches(Array(0..<64),batchSize:16,canContinue:{posted.isEmpty},post:{posted.append($0)}) {
        precondition(!$0); finished=true
    }
    let deadline=Date().addingTimeInterval(1)
    while !finished && Date() < deadline { _ = RunLoop.main.run(mode:.default,before:Date().addingTimeInterval(0.02)) }
    precondition(finished && posted.count == 16)
    print("Native wake, emergency stop, speech isolation and job identifier tests passed")
}

// Used in macOS CI against a real running dashboard and its real worker.
func nativeAPITest() -> Never {
    let api = LocalAPI()
    let deadline = Date().addingTimeInterval(25)
    var completed = false
    var success = false
    func poll(_ job: String) {
        api.json("/api/work/jobs/\(job)/native") { result in
            switch result {
            case .failure(let error): print(error.localizedDescription); completed = true
            case .success(let value):
                if value["terminal"] as? Bool == true {
                    success = value["status"] as? String == "delivered" &&
                        (value["answer"] as? String ?? "").hasSuffix(" = 42")
                    completed = true
                } else {
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.2) { poll(job) }
                }
            }
        }
    }
    api.json("/api/work/voice", body: ["goal":"Calculate 6 * 7","mode":"auto","parent_id":NSNull()]) { result in
        switch result {
        case .failure(let error): print(error.localizedDescription); completed = true
        case .success(let value):
            guard let id = value["id"] as? String, validJob(id) else { completed = true; return }
            poll(id)
        }
    }
    while !completed && Date() < deadline {
        _ = RunLoop.main.run(mode: .default, before: Date().addingTimeInterval(0.05))
    }
    if success { print("Native client submitted a real task and verified its result") }
    exit(success ? 0 : 1)
}
