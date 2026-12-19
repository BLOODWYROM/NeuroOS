import AppKit
import ApplicationServices
import AVFoundation
import Speech
import Foundation

// The UI process does not execute commands. It uses the same loopback API,
// authorization and task policies as the existing NeuroOS runtime.
struct Installation: Decodable {
    let workspace: String
    let python: String
    let workspaceID: String
    let port: Int
}

struct PanelError: LocalizedError {
    let message: String
    var errorDescription: String? { message }
}

final class NoRedirects: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

typealias Payload = [String: Any]
typealias APIReply = (Result<Payload, Error>) -> Void

final class LocalAPI {
    let installation: Installation
    private let redirectDelegate = NoRedirects()
    private lazy var session: URLSession = {
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 4
        config.timeoutIntervalForResource = 8
        config.httpShouldSetCookies = false
        config.connectionProxyDictionary = [:]
        return URLSession(configuration: config, delegate: redirectDelegate, delegateQueue: nil)
    }()
    private var token: String?
    var origin: String { "http://127.0.0.1:\(installation.port)" }

    init(_ installation: Installation) { self.installation = installation }

    func request(_ path: String, body: Payload? = nil, done: @escaping APIReply) {
        guard let url = URL(string: origin + path) else {
            done(.failure(PanelError(message: "Invalid local server address."))); return
        }
        var request = URLRequest(url: url)
        request.cachePolicy = .reloadIgnoringLocalCacheData
        if path == "/api/native-session" || path == "/api/accessibility" {
            request.setValue(installation.workspaceID, forHTTPHeaderField: "X-NeuroOS-Workspace")
        }
        if let body = body {
            guard let token = token else {
                done(.failure(PanelError(message: "Local session not connected."))); return
            }
            do { request.httpBody = try JSONSerialization.data(withJSONObject: body) }
            catch { done(.failure(error)); return }
            request.httpMethod = "POST"
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.setValue(origin, forHTTPHeaderField: "Origin")
            request.setValue(token, forHTTPHeaderField: "X-NeuroOS-Token")
        }
        session.dataTask(with: request) { data, response, error in
            let result: Result<Payload, Error>
            if let error = error { result = .failure(error) }
            else if let response = response as? HTTPURLResponse,
                    let data = data, data.count <= 4_194_304,
                    let json = try? JSONSerialization.jsonObject(with: data) as? Payload {
                result = response.statusCode == 200 ? .success(json) :
                    .failure(PanelError(message: json["error"] as? String ?? "Local server returned \(response.statusCode)."))
            } else { result = .failure(PanelError(message: "Unexpected local server response.")) }
            DispatchQueue.main.async { done(result) }
        }.resume()
    }

    func connect(_ done: @escaping APIReply) {
        request("/api/native-session") { result in
            switch result {
            case .success(let value):
                guard value["product"] as? String == "NeuroOS",
                      value["workspace"] as? String == self.installation.workspaceID,
                      let token = value["token"] as? String, token.count >= 32 else {
                    done(.failure(PanelError(message: "Port is used by a different NeuroOS installation."))); return
                }
                self.token = token
                done(.success(value))
            case .failure(let error): done(.failure(error))
            }
        }
    }
}

// One click starts one bounded recognition session. No listening at login,
// no saved audio, no automatic retry of a partial or failed recognition.
final class VoiceCapture {
    private var sessionID: UUID?
    private var engine: AVAudioEngine?
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var task: SFSpeechRecognitionTask?
    private var recognizer: SFSpeechRecognizer?
    private var silence: Timer?
    private var limit: Timer?
    private var finalWait: Timer?
    private var transcript = ""
    private var ending = false
    var active: Bool { sessionID != nil }
    var onStatus: (String) -> Void = { _ in }
    var onText: (String) -> Void = { _ in }
    var onComplete: (String) -> Void = { _ in }
    var onIdle: () -> Void = {}

    func begin() {
        cancel()
        let id = UUID()
        sessionID = id
        onStatus("Allow microphone and speech recognition if prompted.")
        SFSpeechRecognizer.requestAuthorization { authorization in
            DispatchQueue.main.async {
                guard self.sessionID == id else { return }
                guard authorization == .authorized else {
                    self.fail("Speech recognition permission is off. You can still type."); return
                }
                AVCaptureDevice.requestAccess(for: .audio) { allowed in
                    DispatchQueue.main.async {
                        guard self.sessionID == id else { return }
                        guard allowed else {
                            self.fail("Microphone permission is off. You can still type."); return
                        }
                        self.record(id)
                    }
                }
            }
        }
    }

    private func record(_ id: UUID) {
        let candidates = [Locale(identifier: "en-IN"), Locale.current, Locale(identifier: "en-US")]
            .compactMap { SFSpeechRecognizer(locale: $0) }.filter { $0.isAvailable }
        guard let recognizer = candidates.first(where: { $0.supportsOnDeviceRecognition }) ?? candidates.first else {
            fail("Speech recognition is unavailable. Type your command."); return
        }
        self.recognizer = recognizer
        let engine = AVAudioEngine()
        let node = engine.inputNode
        let format = node.outputFormat(forBus: 0)
        guard format.sampleRate > 0, format.channelCount > 0 else {
            fail("No usable microphone was found."); return
        }
        let request = SFSpeechAudioBufferRecognitionRequest()
        request.shouldReportPartialResults = true
        request.contextualStrings = ["NeuroOS", "WhatsApp", "YouTube", "JioHotstar", "Prime Video", "Netflix", "TextEdit", "Finder", "Apple Music", "Calendar", "Notes"]
        request.requiresOnDeviceRecognition = recognizer.supportsOnDeviceRecognition
        self.engine = engine
        self.request = request
        node.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in
            request.append(buffer)
        }
        engine.prepare()
        do { try engine.start() }
        catch { fail("Microphone could not start: \(error.localizedDescription)"); return }
        onStatus(request.requiresOnDeviceRecognition ? "Listening on-device…" : "Listening with Apple speech recognition…")
        limit = Timer.scheduledTimer(withTimeInterval: 55, repeats: false) { [weak self] _ in self?.finish() }
        task = recognizer.recognitionTask(with: request) { [weak self] result, error in
            DispatchQueue.main.async {
                guard let self = self, self.sessionID == id else { return }
                if let result = result {
                    let text = result.bestTranscription.formattedString
                    if text != self.transcript {
                        self.transcript = text
                        self.onText(text)
                        if !self.ending {
                            self.silence?.invalidate()
                            self.silence = Timer.scheduledTimer(withTimeInterval: 2.6, repeats: false) { [weak self] _ in self?.finish() }
                        }
                    }
                    if result.isFinal && error == nil {
                        let final = self.transcript.trimmingCharacters(in: .whitespacesAndNewlines)
                        self.cancel()
                        if final.isEmpty { self.onStatus("Nothing heard. Try again.") }
                        else { self.onComplete(final) }
                        return
                    }
                }
                if let error = error {
                    self.fail(self.transcript.isEmpty ? "Recognition ended: \(error.localizedDescription)" :
                              "Speech was not finalized. Review the text and press Run.")
                }
            }
        }
    }

    func finish() {
        guard active, !ending else { return }
        guard request != nil else { cancel(); onStatus("Listening cancelled."); return }
        ending = true
        silence?.invalidate()
        limit?.invalidate()
        stopAudio()
        request?.endAudio()
        onStatus("Finalizing your command…")
        finalWait = Timer.scheduledTimer(withTimeInterval: 5, repeats: false) { [weak self] _ in
            self?.fail("Speech not finalized. Review the text and press Run.")
        }
    }

    private func stopAudio() {
        if let engine = engine {
            engine.stop()
            engine.inputNode.removeTap(onBus: 0)
            self.engine = nil
        }
    }

    func cancel() {
        sessionID = nil
        silence?.invalidate(); limit?.invalidate(); finalWait?.invalidate()
        silence = nil; limit = nil; finalWait = nil
        stopAudio()
        if !ending { request?.endAudio() }
        task?.cancel()
        task = nil; request = nil; recognizer = nil; transcript = ""; ending = false
        onIdle()
    }

    private func fail(_ message: String) {
        cancel()
        onStatus(message)
    }
}

final class Companion: NSObject, NSApplicationDelegate, NSWindowDelegate {
    let installation: Installation
    let api: LocalAPI
    let voice = VoiceCapture()
    let synthesizer = AVSpeechSynthesizer()
    var statusItem: NSStatusItem!
    var panel: NSPanel!
    let status = NSTextField(wrappingLabelWithString: "Click the icon and speak.")
    let goal = NSTextView()
    let result = NSTextView()
    let listen = NSButton(title: "Listen", target: nil, action: nil)
    let run = NSButton(title: "Run", target: nil, action: nil)
    let stop = NSButton(title: "Stop", target: nil, action: nil)
    let check = NSButton(title: "Status", target: nil, action: nil)
    let approve = NSButton(title: "Approve", target: nil, action: nil)
    let decline = NSButton(title: "Decline", target: nil, action: nil)
    let speak = NSButton(checkboxWithTitle: "Speak replies", target: nil, action: nil)
    var backend: Process?
    var polling: Timer?
    var pollInFlight = false
    var working = false
    var sent = false
    var awaitingStartReply = false
    var stopRequested = false
    var checking = false
    var requestID = UUID()
    var runID: String?
    var reviewID: String?
    var spokeID: String?
    var menu = NSMenu()

    init(_ installation: Installation) {
        self.installation = installation
        self.api = LocalAPI(installation)
        super.init()
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        if let button = statusItem.button {
            let image = NSImage(systemSymbolName: "waveform", accessibilityDescription: "NeuroOS")
            image?.isTemplate = true
            if let image = image { button.image = image } else { button.title = "N" }
            button.toolTip = "NeuroOS — click to speak; right-click for options"
            button.target = self
            button.action = #selector(clicked(_:))
            button.sendAction(on: [.leftMouseUp, .rightMouseUp])
        }
        for (title, selector) in [("Talk to NeuroOS", #selector(showVoice)),
                                  ("Check app access", #selector(checkAccess)),
                                  ("Accessibility Settings…", #selector(showAccess)),
                                  ("Open web dashboard", #selector(showWeb)),
                                  ("Quit NeuroOS Menu Bar", #selector(quit))] {
            let item = NSMenuItem(title: title, action: selector, keyEquivalent: "")
            item.target = self
            menu.addItem(item)
        }
        buildPanel()
        voice.onStatus = { [weak self] text in self?.status.stringValue = text }
        voice.onText = { [weak self] text in self?.goal.string = text }
        voice.onIdle = { [weak self] in self?.updateButtons() }
        voice.onComplete = { [weak self] text in
            guard let self = self, self.panel.isVisible else { return }
            self.goal.string = text
            self.submit(text)
        }
    }

    func buildPanel() {
        panel = NSPanel(contentRect: NSRect(x: 0, y: 0, width: 418, height: 390),
                        styleMask: [.titled, .closable, .utilityWindow, .nonactivatingPanel],
                        backing: .buffered, defer: false)
        panel.title = "NeuroOS"
        panel.isReleasedWhenClosed = false
        panel.isFloatingPanel = true
        panel.hidesOnDeactivate = false
        panel.collectionBehavior = [.moveToActiveSpace, .fullScreenAuxiliary]
        panel.delegate = self
        let content = NSView(frame: NSRect(x: 0, y: 0, width: 418, height: 390))
        panel.contentView = content

        let heading = NSTextField(labelWithString: "What can I do for you?")
        heading.font = .systemFont(ofSize: 18, weight: .semibold)
        heading.frame = NSRect(x: 18, y: 344, width: 382, height: 28)
        content.addSubview(heading)
        status.font = .systemFont(ofSize: 12)
        status.textColor = .secondaryLabelColor
        status.frame = NSRect(x: 18, y: 300, width: 382, height: 40)
        content.addSubview(status)
        addText(goal, to: content, frame: NSRect(x: 18, y: 232, width: 382, height: 64), editable: true)
        addText(result, to: content, frame: NSRect(x: 18, y: 44, width: 382, height: 148), editable: false)
        result.string = "Your command and result stay in this panel. Speech may use Apple’s service if on-device recognition is unavailable."
        configure(listen, action: #selector(listenClick), frame: NSRect(x: 18, y: 198, width: 90, height: 28), content: content)
        configure(run, action: #selector(runClick), frame: NSRect(x: 114, y: 198, width: 90, height: 28), content: content)
        configure(stop, action: #selector(stopClick), frame: NSRect(x: 210, y: 198, width: 90, height: 28), content: content)
        configure(check, action: #selector(checkClick), frame: NSRect(x: 306, y: 198, width: 94, height: 28), content: content)
        run.keyEquivalent = "\r"
        run.bezelStyle = .rounded
        configure(approve, action: #selector(approveClick), frame: NSRect(x: 18, y: 10, width: 112, height: 28), content: content)
        configure(decline, action: #selector(declineClick), frame: NSRect(x: 138, y: 10, width: 112, height: 28), content: content)
        speak.frame = NSRect(x: 266, y: 10, width: 134, height: 24)
        speak.state = .on
        speak.target = self
        speak.action = #selector(speakToggle)
        content.addSubview(speak)
        updateButtons()
    }

    func addText(_ text: NSTextView, to content: NSView, frame: NSRect, editable: Bool) {
        let scroll = NSScrollView(frame: frame)
        scroll.borderType = .bezelBorder
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = true
        text.frame = NSRect(origin: .zero, size: scroll.contentSize)
        text.font = .systemFont(ofSize: 13)
        text.textContainerInset = NSSize(width: 7, height: 7)
        text.isEditable = editable
        text.isSelectable = true
        text.isRichText = false
        text.isVerticallyResizable = true
        text.isHorizontallyResizable = false
        text.autoresizingMask = [.width]
        text.textContainer?.widthTracksTextView = true
        scroll.documentView = text
        content.addSubview(scroll)
    }

    func configure(_ button: NSButton, action: Selector, frame: NSRect, content: NSView) {
        button.target = self
        button.action = action
        button.bezelStyle = .rounded
        button.frame = frame
        content.addSubview(button)
    }

    func updateButtons() {
        listen.title = voice.active ? "Finish" : "Listen"
        listen.isEnabled = !working && !checking && reviewID == nil
        run.isEnabled = !voice.active && !working && !checking && reviewID == nil
        goal.isEditable = !voice.active && !working && !checking && reviewID == nil
        check.isEnabled = !voice.active && !working && !checking && reviewID == nil
        stop.isEnabled = voice.active || working || reviewID != nil
        approve.isHidden = reviewID == nil
        decline.isHidden = reviewID == nil
        approve.isEnabled = !working
        decline.isEnabled = !working
    }

    @objc func clicked(_ sender: NSStatusBarButton) {
        if NSApp.currentEvent?.type == .rightMouseUp {
            menu.popUp(positioning: nil, at: NSPoint(x: 0, y: 0), in: sender)
        } else { showVoice() }
    }

    func positionPanel() {
        guard let window = statusItem.button?.window, let screen = window.screen else { return }
        let bar = window.frame, visible = screen.visibleFrame
        let x = max(visible.minX + 8, min(bar.midX - panel.frame.width / 2, visible.maxX - panel.frame.width - 8))
        let y = max(visible.minY, visible.maxY - panel.frame.height - 6)
        panel.setFrameOrigin(NSPoint(x: x, y: y))
    }

    @objc func showVoice() {
        positionPanel()
        panel.makeKeyAndOrderFront(nil)
        if !working && !checking && reviewID == nil && !voice.active { startListening() }
    }

    func startListening() {
        guard !working && !checking && reviewID == nil else { return }
        synthesizer.stopSpeaking(at: .immediate)
        goal.string = ""
        result.string = "Pause when you finish speaking. Your final words run automatically. Use Stop to cancel."
        voice.begin()
        updateButtons()
    }
    @objc func listenClick() {
        if voice.active { voice.finish() } else { startListening() }
        updateButtons()
    }
    @objc func runClick() { submit(goal.string) }
    @objc func showWeb() {
        // Deliberately explicit secondary option. No normal voice path opens it.
        ensureBackend(deadline: Date().addingTimeInterval(45)) { [weak self] response in
            guard let self = self else { return }
            if case .success = response, let url = URL(string: self.api.origin) { NSWorkspace.shared.open(url) }
            else if case .failure(let error) = response { self.status.stringValue = error.localizedDescription; self.panel.makeKeyAndOrderFront(nil) }
        }
    }

    func startBackend() throws {
        if let backend = backend, backend.isRunning { return }
        let process = Process()
        var env = ProcessInfo.processInfo.environment
        env["PATH"] = (env["PATH"] ?? "/usr/bin:/bin") + ":/opt/homebrew/bin:/usr/local/bin"
        env["PYTHONUNBUFFERED"] = "1"
        env["NEUROOS_LAUNCHER"] = "menubar"
        process.environment = env
        process.executableURL = URL(fileURLWithPath: installation.python)
        process.arguments = ["-m", "neuroos", "menubar", "--serve", "--port", String(installation.port)]
        process.currentDirectoryURL = URL(fileURLWithPath: installation.workspace)
        process.standardInput = FileHandle.nullDevice
        let directory = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs")
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        let path = directory.appendingPathComponent("NeuroOS-runtime.log")
        if !FileManager.default.fileExists(atPath: path.path) {
            FileManager.default.createFile(atPath: path.path, contents: nil, attributes: [.posixPermissions: 0o600])
        }
        let handle = try FileHandle(forWritingTo: path)
        try handle.seekToEnd()
        process.standardOutput = handle
        process.standardError = handle
        try process.run()
        backend = process
    }

    func ensureBackend(deadline: Date, done: @escaping APIReply) {
        api.connect { response in
            switch response {
            case .success: done(response)
            case .failure(let error):
                let ns = error as NSError
                guard ns.domain == NSURLErrorDomain && ns.code == NSURLErrorCannotConnectToHost else {
                    done(.failure(PanelError(message: "Cannot connect to the correct NeuroOS runtime. Stop any old dashboard and try again. \(error.localizedDescription)"))); return
                }
                guard Date() < deadline else {
                    done(.failure(PanelError(message: "NeuroOS did not start. Check ~/Library/Logs/NeuroOS-runtime.log."))); return
                }
                if let process = self.backend, !process.isRunning {
                    self.backend = nil
                    done(.failure(PanelError(message: "Runtime exited. Check ~/Library/Logs/NeuroOS-runtime.log; run setup in Terminal if needed."))); return
                }
                do { try self.startBackend() }
                catch { done(.failure(error)); return }
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.6) {
                    self.ensureBackend(deadline: deadline, done: done)
                }
            }
        }
    }

    func submit(_ raw: String) {
        guard !working && !checking && reviewID == nil else { return }
        let command = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !command.isEmpty && command.unicodeScalars.count <= 1100 else {
            status.stringValue = "Enter a command of 1–1100 characters."; return
        }
        voice.cancel()
        goal.string = command
        requestID = UUID()
        let id = requestID
        working = true; sent = false; runID = nil
        awaitingStartReply = false; stopRequested = false
        result.string = ""
        status.stringValue = "Starting NeuroOS…"
        updateButtons()
        ensureBackend(deadline: Date().addingTimeInterval(45)) { response in
            guard self.requestID == id, self.working else { return }
            switch response {
            case .failure(let error): self.fail(error.localizedDescription)
            case .success:
                self.sent = true
                self.awaitingStartReply = true
                self.status.stringValue = "Running your command…"
                self.api.request("/api/start", body: ["goal": command]) { reply in
                    guard self.requestID == id else { return }
                    self.awaitingStartReply = false
                    switch reply {
                    case .success(let state):
                        self.runID = state["id"] as? String
                        self.render(state)
                        if self.stopRequested && (self.working || self.reviewID != nil) {
                            self.requestStop()
                        } else { self.schedulePoll() }
                    case .failure(let error):
                        self.fail("Command was not confirmed: \(error.localizedDescription). Check status before retrying.")
                    }
                }
            }
        }
    }

    func schedulePoll() {
        polling?.invalidate(); polling = nil
        guard working else { return }
        polling = Timer.scheduledTimer(withTimeInterval: 0.8, repeats: true) { [weak self] _ in self?.poll() }
    }
    func poll() {
        guard working, !pollInFlight else { return }
        pollInFlight = true
        let id = requestID
        api.request("/api/state") { response in
            self.pollInFlight = false
            guard self.requestID == id, self.working else { return }
            switch response {
            case .success(let state): self.render(state)
            case .failure(let error): self.fail("Lost connection. Check the runtime before retrying. \(error.localizedDescription)")
            }
        }
    }

    func render(_ state: Payload) {
        guard let id = runID, state["id"] as? String == id else {
            fail("The active mission changed. Check status before retrying."); return
        }
        let busy = (state["live"] as? Payload)?["busy"] as? Bool ?? false
        if !busy, let pending = state["pending_plan"] as? Payload,
           let review = pending["id"] as? String, let plan = pending["plan"] as? Payload {
            reviewID = review; working = false
            polling?.invalidate(); polling = nil
            status.stringValue = "Review this plan before running it."
            var lines = [plan["summary"] as? String ?? "Proposed plan"]
            for (index, step) in (plan["steps"] as? [Payload] ?? []).enumerated() {
                lines.append("\(index + 1). \(step["tool"] as? String ?? "Action") — \(step["target"] as? String ?? "")")
                if let text = step["content"] as? String, !text.isEmpty { lines.append(text) }
            }
            if let remaining = plan["remaining"] as? [String], !remaining.isEmpty {
                lines.append("Not included: " + remaining.joined(separator: " · "))
            }
            result.string = lines.joined(separator: "\n\n")
        } else if busy {
            working = true
            status.stringValue = "Working…"
            if let timeline = state["timeline"] as? [Payload], let last = timeline.last?["message"] as? String {
                result.string = last
            }
        } else {
            working = false; sent = false; reviewID = nil
            polling?.invalidate(); polling = nil
            let terminal = state["status"] as? String ?? "unknown"
            let output = state["mission_result"] as? Payload ?? [:]
            let summary = output["summary"] as? String ?? terminal
            var lines = [summary]
            for key in ["text", "detail", "path"] {
                if let text = output[key] as? String, !text.isEmpty, !lines.contains(text) { lines.append(text) }
            }
            for item in output["outcomes"] as? [Payload] ?? [] {
                lines.append("\(item["target"] as? String ?? "Task"): \(item["status"] as? String ?? "unknown")")
            }
            for file in output["artifacts"] as? [Payload] ?? [] {
                if let path = file["path"] as? String { lines.append(path) }
                else if let name = file["name"] as? String { lines.append("Created: " + name) }
            }
            result.string = lines.joined(separator: "\n\n")
            status.stringValue = terminal.replacingOccurrences(of: "_", with: " ").capitalized
            if speak.state == .on, spokeID != id, terminal != "stopped", panel.isVisible {
                spokeID = id
                let reply = state["intent"] as? String == "answer" ? (output["text"] as? String ?? summary) : summary
                let utterance = AVSpeechUtterance(string: String(reply.prefix(3500)))
                utterance.voice = AVSpeechSynthesisVoice(language: "en-IN")
                synthesizer.speak(utterance)
            }
        }
        updateButtons()
    }

    @objc func speakToggle() {
        if speak.state == .off { synthesizer.stopSpeaking(at: .immediate) }
    }

    @objc func checkClick() {
        guard !working && !checking && !voice.active else { return }
        checking = true
        updateButtons()
        status.stringValue = "Checking current mission…"
        api.connect { response in
            switch response {
            case .failure(let error):
                self.checking = false
                self.fail("Runtime not reachable: \(error.localizedDescription)")
            case .success:
                self.api.request("/api/state") { reply in
                    self.checking = false
                    switch reply {
                    case .failure(let error): self.fail(error.localizedDescription)
                    case .success(let state):
                        self.runID = state["id"] as? String
                        guard self.runID != nil else {
                            self.status.stringValue = "No active mission."
                            self.updateButtons(); return
                        }
                        self.sent = true
                        self.spokeID = self.runID
                        self.render(state)
                        self.schedulePoll()
                    }
                }
            }
        }
    }

    @objc func approveClick() { review(true) }
    @objc func declineClick() { review(false) }
    func review(_ allowed: Bool) {
        guard let id = reviewID, !working else { return }
        working = true
        awaitingStartReply = true
        stopRequested = false
        reviewID = nil
        updateButtons()
        api.request("/api/approve_plan", body: ["id": id, "allowed": allowed]) { response in
            self.awaitingStartReply = false
            switch response {
            case .success(let state):
                self.render(state)
                if self.stopRequested && (self.working || self.reviewID != nil) {
                    self.requestStop()
                } else { self.schedulePoll() }
            case .failure(let error): self.fail("Review not confirmed: \(error.localizedDescription)")
            }
        }
    }
    @objc func stopClick() {
        synthesizer.stopSpeaking(at: .immediate)
        if voice.active {
            voice.cancel(); status.stringValue = "Listening cancelled."; return
        }
        if working && !sent {
            requestID = UUID(); working = false
            status.stringValue = "Command cancelled before submission."
            updateButtons(); return
        }
        guard working || reviewID != nil else { return }
        if awaitingStartReply {
            stopRequested = true
            status.stringValue = "Stop requested; waiting for command acceptance…"
            return
        }
        requestStop()
    }
    func requestStop() {
        guard let mission = runID else { fail("Check Status before stopping a mission."); return }
        let id = UUID()
        requestID = id
        polling?.invalidate()
        working = true
        updateButtons()
        status.stringValue = "Requesting stop…"
        // Keep the current generation and never retry a POST automatically.
        api.request("/api/stop", body: ["id": mission]) { response in
            guard self.requestID == id else { return }
            switch response {
            case .success(let state):
                self.render(state); self.schedulePoll()
            case .failure(let error): self.fail("Stop not confirmed: \(error.localizedDescription)")
            }
        }
    }

    func fail(_ message: String) {
        working = false; sent = false; awaitingStartReply = false
        reviewID = nil
        polling?.invalidate(); polling = nil
        status.stringValue = message
        result.string = message
        updateButtons()
    }

    func windowWillClose(_ notification: Notification) {
        voice.cancel()
        synthesizer.stopSpeaking(at: .immediate)
        if working && !sent { requestID = UUID(); working = false; updateButtons() }
    }
    @objc func checkAccess() {
        guard !working, !checking, !voice.active, reviewID == nil else { return }
        positionPanel()
        panel.makeKeyAndOrderFront(nil)
        checking = true
        updateButtons()
        status.stringValue = "Checking runtime access…"
        ensureBackend(deadline: Date().addingTimeInterval(45)) { [weak self] response in
            guard let self = self else { return }
            if case .failure(let error) = response {
                self.checking = false
                self.updateButtons()
                self.status.stringValue = "Could not check access"
                self.result.string = error.localizedDescription
                return
            }
            self.api.request("/api/accessibility") { reply in
                self.checking = false
                self.updateButtons()
                switch reply {
                case .failure(let error):
                    self.status.stringValue = "Could not check access"
                    self.result.string = error.localizedDescription
                case .success(let value):
                    let runtime = value["accessibility"] as? Bool
                    let native = value["native_control_enabled"] as? Bool ?? false
                    let launcher = value["launcher"] as? String ?? "unknown"
                    let version = value["version"] as? String ?? "unknown"
                    let panelTrusted = AXIsProcessTrusted()
                    self.status.stringValue = runtime == true && native ? "In-app control ready" : "In-app access needs attention"
                    var lines = [
                        "Runtime version: " + version,
                        "Runtime host: " + launcher,
                        "Runtime Accessibility: " + (runtime == true ? "GRANTED" : runtime == false ? "NOT GRANTED" : "UNKNOWN"),
                        "Menu bar app Accessibility: " + (panelTrusted ? "GRANTED" : "NOT GRANTED"),
                        "Native control: " + (native ? "enabled" : "disabled")
                    ]
                    if !native {
                        lines.append("Enable in-app control in NeuroOS setup.")
                    }
                    if runtime != true {
                        if value["bridge"] as? Bool == false {
                            lines.append("The Python Accessibility bridge is unavailable. Install pyobjc-framework-ApplicationServices in your NeuroOS environment.")
                        }
                        lines.append("Use the Terminal recovery in the setup guide. Quit this panel and start NeuroOS with launch --no-browser from a Terminal that reports GRANTED. Then reopen the waveform.")
                    } else if native {
                        lines.append("The runtime can request supported Accessibility actions. Try your original command again.")
                    }
                    self.result.string = lines.joined(separator: "\n")
                }
            }
        }
    }

    @objc func showAccess() {
        if let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"),
           NSWorkspace.shared.open(url) { return }
        status.stringValue = "Open System Settings → Privacy & Security → Accessibility."
        panel.makeKeyAndOrderFront(nil)
    }

    @objc func quit() { NSApp.terminate(nil) }
    func applicationWillTerminate(_ notification: Notification) {
        voice.cancel()
        synthesizer.stopSpeaking(at: .immediate)
        polling?.invalidate()
        // Stop only the runtime started by this companion.
        if let backend = backend, backend.isRunning { backend.interrupt() }
    }
}

do {
    guard let url = Bundle.main.url(forResource: "installation", withExtension: "json") else {
        throw PanelError(message: "Missing NeuroOS installation configuration.")
    }
    let installation = try JSONDecoder().decode(Installation.self, from: Data(contentsOf: url))
    guard (1...65535).contains(installation.port) else { throw PanelError(message: "Invalid local port.") }
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)
    let companion = Companion(installation)
    app.delegate = companion
    withExtendedLifetime(companion) { app.run() }
} catch {
    let alert = NSAlert()
    alert.messageText = "NeuroOS could not start"
    alert.informativeText = error.localizedDescription
    alert.runModal()
    exit(1)
}
