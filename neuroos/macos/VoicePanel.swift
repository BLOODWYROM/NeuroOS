import AppKit
import ApplicationServices
import UserNotifications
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
        if path == "/api/native-session" || path == "/api/accessibility" || path == "/api/briefing" {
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

// Keep the same audio stream across the wake word and its command. Standby,
// addressed speech and wake-only follow-ups always stay on device.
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
    private var state = FlokiWake(.manual)
    var busy: Bool { sessionID != nil }
    var active: Bool { busy && state.mode != .standby }
    var onStatus: (String) -> Void = { _ in }
    var onText: (String) -> Void = { _ in }
    var onComplete: (String) -> Void = { _ in }
    var onIdle: () -> Void = {}
    var onWake: () -> Void = {}
    var onWakeFailure: (String) -> Void = { _ in }

    func begin(_ mode: FlokiWake.Mode = .manual) {
        if busy { cancel() }
        let id = UUID()
        state = FlokiWake(mode)
        sessionID = id
        if SFSpeechRecognizer.authorizationStatus() == .authorized &&
            AVCaptureDevice.authorizationStatus(for: .audio) == .authorized {
            record(id)
            return
        }
        onStatus("Allow microphone and speech recognition if prompted.")
        SFSpeechRecognizer.requestAuthorization { authorization in
            DispatchQueue.main.async {
                guard self.sessionID == id else { return }
                guard authorization == .authorized else {
                    self.fail("Speech Recognition access is off. You can still type."); return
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
        let local = candidates.first(where: { $0.supportsOnDeviceRecognition })
        guard let recognizer = local ?? (state.mode == .manual ? candidates.first : nil) else {
            fail(state.mode == .manual ? "Speech recognition is unavailable. Type your command." :
                 "On-device speech recognition unavailable. Hey Floki is off. Try Listen.")
            return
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
        request.contextualStrings = ["Hey Floki", "Floki", "NeuroOS", "WhatsApp", "YouTube", "JioHotstar", "Prime Video", "Netflix", "TextEdit", "Finder", "Apple Music", "Calendar", "Notes"]
        request.requiresOnDeviceRecognition = state.mode != .manual || recognizer.supportsOnDeviceRecognition
        self.engine = engine
        self.request = request
        node.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in
            request.append(buffer)
        }
        engine.prepare()
        do { try engine.start() }
        catch { fail("Microphone could not start: \(error.localizedDescription)"); return }
        if state.mode != .standby {
            onStatus(request.requiresOnDeviceRecognition ? "Listening on-device…" : "Listening with Apple speech recognition…")
        }
        limit = Timer.scheduledTimer(withTimeInterval: state.mode == .standby ? 45 : 55, repeats: false) { [weak self] _ in
            guard let self = self, self.sessionID == id else { return }
            if self.state.mode == .standby { self.cancel() } else { self.finish() }
        }
        if state.mode == .followUp { scheduleSilence(id, seconds: 9) }
        task = recognizer.recognitionTask(with: request) { [weak self] result, error in
            DispatchQueue.main.async {
                guard let self = self, self.sessionID == id else { return }
                if let error = error {
                    if (error as NSError).code == 1110 {
                        if self.active { self.onStatus("Nothing heard. Try again.") }
                        self.cancel()
                    } else {
                        self.fail("Speech recognition stopped. No command ran. \(error.localizedDescription)")
                    }
                    return
                }
                if let result = result {
                    self.receive(result.bestTranscription.formattedString, final: result.isFinal, id: id)
                }
            }
        }
    }

    private func receive(_ text: String, final: Bool, id: UUID) {
        let wasWaiting = state.mode == .standby
        let event = state.read(text, final: final)
        if wasWaiting && state.mode == .addressed {
            onWake()
            onStatus("Floki is listening on-device…")
        }
        switch event {
        case .ignore:
            // Start a fresh utterance after unrelated conversation ends.
            if wasWaiting { scheduleSilence(id, seconds: 1.4) }
        case .idle:
            if active { onText(""); onStatus("No complete command heard.") }
            cancel()
        case .preview(let command):
            if wasWaiting || command != transcript {
                transcript = command
                onText(command)
                scheduleSilence(id, seconds: command.isEmpty ? 9 : 2.6)
            }
        case .listen:
            // Some devices finalize the wake word before the next sentence.
            let allowFollowUp = !ending
            cancel()
            onText("")
            if allowFollowUp { begin(.followUp) }
            else { onStatus("No command heard. Say Hey Floki to try again.") }
        case .command(let command):
            cancel()
            onComplete(command)
        }
    }

    private func scheduleSilence(_ id: UUID, seconds: TimeInterval) {
        guard !ending else { return }
        silence?.invalidate()
        silence = Timer.scheduledTimer(withTimeInterval: seconds, repeats: false) { [weak self] _ in
            guard let self = self, self.sessionID == id else { return }
            if self.state.mode == .standby { self.cancel() }
            else if self.transcript.isEmpty {
                self.cancel(); self.onStatus("No command heard. Say Hey Floki to try again.")
            } else { self.finish() }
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

    func stopStandby() {
        if busy && state.mode == .standby { cancel() }
    }
    func disableWake() {
        if busy && state.mode != .manual { cancel() }
    }
    func cancel() {
        guard busy else { return }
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
        let fromWake = state.mode != .manual
        cancel()
        if fromWake { onWakeFailure(message) } else { onStatus(message) }
    }
}

final class PulseOrb: NSView {
    var mode = "idle"
    private var timer: Timer?
    private var phase: CGFloat = 0
    func setMode(_ value:String) {
        if value == mode { return }
        mode = value
        timer?.invalidate(); timer = nil
        if value != "idle" {
            timer = Timer.scheduledTimer(withTimeInterval:0.05,repeats:true) { [weak self] _ in
                guard let self = self else { return }
                self.phase += 0.08
                self.needsDisplay = true
            }
        }
        needsDisplay = true
    }
    deinit { timer?.invalidate() }
    override func draw(_ dirtyRect:NSRect) {
        let center = NSPoint(x:bounds.midX,y:bounds.midY)
        let tint = NSColor(red:0.29,green:0.91,blue:0.83,alpha:1)
        let accent = mode == "working" ? NSColor(red:0.40,green:0.68,blue:1,alpha:1) : tint
        for i in 0..<5 {
            let radius = CGFloat(16+i*7)
            accent.withAlphaComponent(CGFloat(0.20-Double(i)*0.023)).setFill()
            NSBezierPath(ovalIn:NSRect(x:center.x-radius,y:center.y-radius,width:radius*2,height:radius*2)).fill()
        }
        for i in 0..<3 {
            let ring=NSBezierPath()
            let start = phase*CGFloat(28+i*6)+CGFloat(i*82)
            ring.appendArc(withCenter:center,radius:CGFloat(27+i*7),startAngle:start,endAngle:start+CGFloat(242-i*35))
            ring.lineWidth=1.8-CGFloat(i)*0.35
            accent.withAlphaComponent(0.9-CGFloat(i)*0.2).setStroke()
            ring.stroke()
        }
        let wave=NSBezierPath()
        for i in 0..<33 {
            let x=center.x-20+CGFloat(i)*1.25
            let amp:CGFloat = mode == "idle" ? 4 : 9
            let y=center.y+sin(CGFloat(i)*0.54+phase*2)*amp
            if i==0 { wave.move(to:NSPoint(x:x,y:y)) } else { wave.line(to:NSPoint(x:x,y:y)) }
        }
        wave.lineWidth=1.7
        accent.setStroke(); wave.stroke()
    }
}

final class Companion: NSObject, NSApplicationDelegate, NSWindowDelegate, AVSpeechSynthesizerDelegate, UNUserNotificationCenterDelegate {
    let installation: Installation
    let api: LocalAPI
    let voice = VoiceCapture()
    let orb = PulseOrb()
    var wakeEnabled = false
    var followups = false
    var proactive = false
    var wakeItem: NSMenuItem?
    var launchWakeItem: NSMenuItem?
    var wakeAtLaunch: Bool {
        get { UserDefaults.standard.bool(forKey: "FlokiWakeAtLaunch") }
        set { UserDefaults.standard.set(newValue, forKey: "FlokiWakeAtLaunch") }
    }
    var followItem: NSMenuItem?
    var alertItem: NSMenuItem?
    var reminderPoll: Timer?
    var alertBusy = false
    var restoreScreen = false
    var closing = false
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
            let image = NSImage(systemSymbolName: "waveform", accessibilityDescription: "Floki")
            image?.isTemplate = true
            if let image = image { button.image = image } else { button.title = "F" }
            button.toolTip = "Floki — click to speak; right-click for options"
            button.target = self
            button.action = #selector(clicked(_:))
            button.sendAction(on: [.leftMouseUp, .rightMouseUp])
        }
        for (title, selector) in [("Talk to Floki", #selector(showVoice)),
                                  ("Check app access", #selector(checkAccess)),
                                  ("Accessibility Settings…", #selector(showAccess)),
                                  ("Open web dashboard", #selector(showWeb)),
                                  ("Quit NeuroOS Menu Bar", #selector(quit))] {
            let item = NSMenuItem(title: title, action: selector, keyEquivalent: "")
            item.target = self
            menu.addItem(item)
        }
        let w = NSMenuItem(title:"Enable Hey Floki",action:#selector(toggleWake),keyEquivalent:"")
        let launchWake = NSMenuItem(title:"Enable Hey Floki at launch",action:#selector(toggleLaunchWake),keyEquivalent:"")
        launchWakeItem = launchWake
        let f = NSMenuItem(title:"Conversation mode",action:#selector(toggleFollowups),keyEquivalent:"")
        let a = NSMenuItem(title:"Reminder notifications",action:#selector(toggleAlerts),keyEquivalent:"")
        for (index,item) in [w,launchWake,f,a].enumerated() { item.target=self; menu.insertItem(item,at:index+1) }
        wakeItem=w; followItem=f; alertItem=a
        synthesizer.delegate=self
        UNUserNotificationCenter.current().delegate=self
        voice.onWake = { [weak self] in
            guard let self = self else { return }
            self.positionPanel()
            self.panel.makeKeyAndOrderFront(nil)
            self.goal.string = ""
            self.result.string = "Listening for one command. Pause to run it or press Stop to cancel."
            self.updateButtons()
        }
        voice.onWakeFailure = { [weak self] text in
            guard let self = self else { return }
            self.wakeEnabled = false
            self.wakeAtLaunch = false
            self.updateButtons()
            self.positionPanel()
            self.panel.makeKeyAndOrderFront(nil)
            self.status.stringValue = "Hey Floki is off."
            self.result.string = text
        }
        buildPanel()
        if UserDefaults.standard.bool(forKey:"NeuroOSReminders") {
            startAlerts(requestPermission:false)
        }
        voice.onStatus = { [weak self] text in self?.status.stringValue = text }
        voice.onText = { [weak self] text in self?.goal.string = text }
        voice.onIdle = { [weak self] in self?.updateButtons() }
        voice.onComplete = { [weak self] text in
            guard let self = self, self.panel.isVisible else { return }
            self.goal.string = text
            self.submit(text)
        }
        if wakeAtLaunch {
            wakeEnabled = true
            updateButtons()
            refreshWake()
        }
    }

    func buildPanel() {
        panel = NSPanel(contentRect: NSRect(x: 0, y: 0, width: 450, height: 510),
                        styleMask: [.titled, .closable, .utilityWindow, .nonactivatingPanel],
                        backing: .buffered, defer: false)
        panel.title = "Floki · NeuroOS"
        panel.appearance = NSAppearance(named:.darkAqua)
        panel.isReleasedWhenClosed = false
        panel.isFloatingPanel = true
        panel.hidesOnDeactivate = false
        panel.collectionBehavior = [.moveToActiveSpace, .fullScreenAuxiliary]
        panel.delegate = self
        let content = NSView(frame: NSRect(x: 0, y: 0, width: 450, height: 510))
        content.wantsLayer = true
        content.layer?.backgroundColor=NSColor(red:0.055,green:0.088,blue:0.125,alpha:1).cgColor
        panel.contentView = content

        let heading = NSTextField(labelWithString:"FLOKI")
        heading.font = .monospacedSystemFont(ofSize:14,weight:.semibold)
        heading.textColor=NSColor(red:0.53,green:0.93,blue:0.88,alpha:1)
        heading.alignment = .center
        heading.frame=NSRect(x:18,y:478,width:414,height:23)
        content.addSubview(heading)
        orb.frame=NSRect(x:175,y:382,width:100,height:96)
        content.addSubview(orb)
        status.font = .systemFont(ofSize:12)
        status.textColor = .secondaryLabelColor
        status.alignment = .center
        status.frame = NSRect(x:18,y:341,width:414,height:43)
        content.addSubview(status)
        addText(goal,to:content,frame:NSRect(x:18,y:275,width:414,height:62),editable:true)
        addText(result,to:content,frame:NSRect(x:18,y:44,width:414,height:190),editable:false)
        result.string = "Click Listen or right-click the waveform and enable Hey Floki. Try “Floki, open Notes.”"
        configure(listen,action:#selector(listenClick),frame:NSRect(x:18,y:240,width:98,height:28),content:content)
        configure(run,action:#selector(runClick),frame:NSRect(x:123,y:240,width:98,height:28),content:content)
        configure(stop,action:#selector(stopClick),frame:NSRect(x:228,y:240,width:98,height:28),content:content)
        configure(check,action:#selector(checkClick),frame:NSRect(x:333,y:240,width:99,height:28),content:content)
        run.keyEquivalent = "\r"
        run.bezelStyle = .rounded
        configure(approve,action:#selector(approveClick),frame:NSRect(x:18,y:10,width:124,height:28),content:content)
        configure(decline,action:#selector(declineClick),frame:NSRect(x:148,y:10,width:116,height:28),content:content)
        speak.frame = NSRect(x:286,y:10,width:146,height:24)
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
        text.backgroundColor=NSColor(red:0.09,green:0.14,blue:0.19,alpha:1)
        text.textColor=NSColor(red:0.90,green:0.95,blue:0.99,alpha:1)
        text.insertionPointColor = .systemTeal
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
        let mode = working ? "working" : voice.active ? "listening" : "idle"
        orb.setMode(panel.isVisible ? mode : "idle")
        wakeItem?.title = wakeEnabled ? "Disable Hey Floki" : "Enable Hey Floki"
        wakeItem?.state = wakeEnabled ? .on : .off
        launchWakeItem?.state = wakeAtLaunch ? .on : .off
        followItem?.state = followups ? .on : .off
        alertItem?.state = proactive ? .on : .off
        if let button=statusItem.button {
            button.toolTip=wakeEnabled ? "NeuroOS · Hey Floki enabled (on-device)" : "Floki — click to speak"
            button.image=NSImage(systemSymbolName:wakeEnabled ? "waveform.circle.fill" : "waveform",accessibilityDescription:"Floki")
            button.image?.isTemplate=true
        }
        if wakeEnabled {
            DispatchQueue.main.asyncAfter(deadline:.now()+0.6) { [weak self] in self?.refreshWake() }
        }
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
        voice.stopStandby()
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
        let command = FlokiWake.command(in: raw) ?? raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if command.isEmpty && !raw.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            startListening()
            return
        }
        guard !command.isEmpty && command.unicodeScalars.count <= 1100 else {
            status.stringValue = "Enter a command of 1–1100 characters."; return
        }
        synthesizer.stopSpeaking(at:.immediate)
        voice.cancel()
        let screenPattern = #"^(?:please\s+)?(?:(?:look at|describe|explain|summarize|analy[sz]e|read)\s+(?:my|the|this)\s+(?:screen|code|error|pdf|window|document)|what(?:'s| is)\s+(?:on|shown on)\s+my screen)"#
        restoreScreen = command.range(of:screenPattern,options:[.regularExpression,.caseInsensitive]) != nil
        if restoreScreen { panel.orderOut(nil) }
        goal.string = command
        requestID = UUID()
        let id = requestID
        working = true; sent = false; runID = nil
        awaitingStartReply = false; stopRequested = false
        result.string = ""
        status.stringValue = "Floki is working…"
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
            if restoreScreen { restoreScreen=false; panel.makeKeyAndOrderFront(nil) }
            status.stringValue = terminal.replacingOccurrences(of: "_", with: " ").capitalized
            if speak.state == .on, spokeID != id, terminal != "stopped", panel.isVisible {
                spokeID = id
                let reply = state["intent"] as? String == "answer" ? (output["text"] as? String ?? summary) : summary
                let utterance = AVSpeechUtterance(string: String(reply.prefix(3500)))
                utterance.voice = AVSpeechSynthesisVoice.speechVoices()
                    .filter { $0.language == "en-IN" }
                    .max { $0.quality.rawValue < $1.quality.rawValue } ?? AVSpeechSynthesisVoice(language:"en-IN")
                synthesizer.speak(utterance)
            } else {
                DispatchQueue.main.asyncAfter(deadline:.now()+0.6) { [weak self] in self?.refreshWake() }
            }
        }
        updateButtons()
    }

    func refreshWake() {
        guard !closing, wakeEnabled, !voice.busy, !working, !checking,
              reviewID == nil, !synthesizer.isSpeaking else { return }
        voice.begin(.standby)
    }
    @objc func toggleWake() {
        wakeEnabled.toggle()
        if wakeEnabled {
            refreshWake()
        } else {
            wakeAtLaunch = false
            voice.disableWake()
            status.stringValue = "Hey Floki is off."
        }
        updateButtons()
    }
    @objc func toggleLaunchWake() {
        wakeAtLaunch.toggle()
        if wakeAtLaunch && !wakeEnabled { toggleWake() }
        else { updateButtons() }
    }
    @objc func toggleFollowups() {
        followups.toggle()
        updateButtons()
    }
    func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didFinish utterance: AVSpeechUtterance) {
        DispatchQueue.main.async { [weak self] in
            guard let self=self, !self.closing else { return }
            if self.followups && self.panel.isVisible && !self.working && !self.checking && self.reviewID == nil && !self.voice.active {
                self.startListening()
            } else { self.refreshWake() }
        }
    }
    @objc func toggleAlerts() {
        if proactive {
            proactive=false
            UserDefaults.standard.set(false,forKey:"NeuroOSReminders")
            reminderPoll?.invalidate(); reminderPoll=nil
            updateButtons()
        } else { startAlerts(requestPermission:true) }
    }
    func startAlerts(requestPermission:Bool) {
        let center=UNUserNotificationCenter.current()
        let begin: (Bool) -> Void = { [weak self] granted in
            DispatchQueue.main.async {
                guard let self=self, !self.closing else { return }
                self.proactive=granted
                UserDefaults.standard.set(granted,forKey:"NeuroOSReminders")
                self.updateButtons()
                guard granted else {
                    if requestPermission {
                        self.positionPanel(); self.panel.makeKeyAndOrderFront(nil)
                        self.status.stringValue="Enable NeuroOS notifications in System Settings."
                    }
                    return
                }
                self.ensureBackend(deadline:Date().addingTimeInterval(45)) { _ in
                    guard self.proactive else { return }
                    self.reminderPoll?.invalidate()
                    self.reminderPoll=Timer.scheduledTimer(withTimeInterval:12,repeats:true) { [weak self] _ in self?.pollAlerts() }
                    self.pollAlerts()
                }
            }
        }
        if requestPermission {
            center.requestAuthorization(options:[.alert,.sound]) { granted,_ in begin(granted) }
        } else {
            center.getNotificationSettings { settings in
                begin(settings.authorizationStatus == .authorized || settings.authorizationStatus == .provisional)
            }
        }
    }
    func pollAlerts() {
        guard proactive, !alertBusy else { return }
        alertBusy=true
        api.request("/api/briefing") { [weak self] reply in
            guard let self=self else { return }
            self.alertBusy=false
            guard self.proactive,case .success(let payload)=reply else { return }
            let alerts=payload["alerts"] as? [Payload] ?? []
            var seen=UserDefaults.standard.stringArray(forKey:"NeuroOSSeenAlerts") ?? []
            for alert in alerts.reversed() {
                guard let id=alert["id"] as? String,!seen.contains(id) else { continue }
                seen.append(id)
                let content=UNMutableNotificationContent()
                content.title="Floki · NeuroOS"
                content.body = alert["kind"] as? String == "watch" ?
                    "Your internship search has an update. Ask for your daily briefing." :
                    "A reminder is due. Ask Floki to list your reminders."
                content.sound = .default
                UNUserNotificationCenter.current().add(UNNotificationRequest(identifier:id,content:content,trigger:nil))
            }
            UserDefaults.standard.set(Array(seen.suffix(100)),forKey:"NeuroOSSeenAlerts")
        }
    }
    func userNotificationCenter(_ center:UNUserNotificationCenter,willPresent notification:UNNotification,withCompletionHandler completionHandler:@escaping (UNNotificationPresentationOptions)->Void) {
        completionHandler([.banner,.sound])
    }
    @objc func speakToggle() {
        if speak.state == .off { synthesizer.stopSpeaking(at: .immediate); refreshWake() }
    }

    @objc func checkClick() {
        guard !working && !checking && !voice.active else { return }
        checking = true
        voice.stopStandby()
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
            if restoreScreen { restoreScreen=false; panel.makeKeyAndOrderFront(nil) }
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
        if restoreScreen { restoreScreen=false; panel.makeKeyAndOrderFront(nil) }
        updateButtons()
        refreshWake()
    }

    func windowWillClose(_ notification: Notification) {
        orb.setMode("idle")
        voice.cancel()
        synthesizer.stopSpeaking(at: .immediate)
        if working && !sent { requestID = UUID(); working = false; updateButtons() }
    }
    @objc func checkAccess() {
        guard !working, !checking, !voice.active, reviewID == nil else { return }
        positionPanel()
        panel.makeKeyAndOrderFront(nil)
        checking = true
        voice.stopStandby()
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
        closing=true
        reminderPoll?.invalidate()
        orb.setMode("idle")
        voice.cancel()
        synthesizer.stopSpeaking(at: .immediate)
        polling?.invalidate()
        // Stop only the runtime started by this companion.
        if let backend = backend, backend.isRunning { backend.interrupt() }
    }
}

@main
struct FlokiApp {
    static func main() {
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
    }
}
