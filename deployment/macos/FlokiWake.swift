import AppKit
import ApplicationServices
@preconcurrency import AVFoundation
import Speech
import CryptoKit

if CommandLine.arguments.contains("--self-test") {
    coreTests()
    macCoreTests()
    macVisualTests()
    exit(0)
}
if CommandLine.arguments.contains("--mac-ocr-check") { macOCRTest(); exit(0) }
if CommandLine.arguments.contains("--mac-launch-check") { macLaunchTest() }
if CommandLine.arguments.contains("--api-check") { nativeAPITest() }
if CommandLine.arguments.contains("--quit-existing") {
    let expected = CommandLine.arguments.last!
    for app in NSRunningApplication.runningApplications(withBundleIdentifier: "com.neuroos.floki.wake")
        where app.bundleURL?.standardizedFileURL.path == expected && app.processIdentifier != ProcessInfo.processInfo.processIdentifier {
        if !app.terminate() { exit(1) }
        let limit = Date().addingTimeInterval(5)
        while !app.isTerminated && Date() < limit { Thread.sleep(forTimeInterval: 0.1) }
        if !app.isTerminated { exit(1) }
    }
    exit(0)
}

private let flokiWindowColor = NSColor(srgbRed: 0.065, green: 0.095, blue: 0.133, alpha: 1)
private let field = NSColor(srgbRed: 0.10, green: 0.16, blue: 0.20, alpha: 1)
private let mint = NSColor(srgbRed: 0.36, green: 0.92, blue: 0.79, alpha: 1)

final class Orb: NSView {
    var active = false { didSet { needsDisplay = true } }
    override var intrinsicContentSize: NSSize { NSSize(width: 108, height: 108) }
    override func draw(_ dirtyRect: NSRect) {
        let center = NSPoint(x: bounds.midX, y: bounds.midY)
        for r in [50.0, 44.0, 37.0] {
            let circle = NSBezierPath(ovalIn: NSRect(x:center.x-r, y:center.y-r, width:2*r,height:2*r))
            mint.withAlphaComponent(active ? 0.16 : 0.05).setFill()
            circle.fill()
            mint.withAlphaComponent(active ? 0.75 : 0.28).setStroke()
            circle.lineWidth = 1.4
            circle.stroke()
        }
        let wave = NSBezierPath()
        wave.move(to: NSPoint(x:center.x-25,y:center.y-4))
        for x in 0...50 {
            wave.line(to:NSPoint(x:center.x-25+CGFloat(x),
                  y:center.y+CGFloat(sin(Double(x)*0.26)) * (active ? 12 : 5)))
        }
        mint.setStroke(); wave.lineWidth = 2.0; wave.stroke()
    }
}

final class Wake: NSObject, NSApplicationDelegate, NSWindowDelegate, AVSpeechSynthesizerDelegate {
    private let engine = AVAudioEngine()
    private let synthesizer = AVSpeechSynthesizer()
    private let recognizer = SFSpeechRecognizer(locale: Locale(identifier: "en-US"))
    private var recognition: SFSpeechRecognitionTask?
    private var generation = 0
    private var taskGeneration = 0
    private var voiceRequest:String?
    private var currentUtterance:AVSpeechUtterance?
    private var pendingStops:[String:String] = [:]
    private var tapped = false
    private var enabled = false
    private var permissionGranted = false
    private var capturing = false
    private var wakeInSession = false
    private var silence: DispatchWorkItem?
    private var idle: DispatchWorkItem?
    private var lastWords = ""
    private var item: NSStatusItem!
    private let menuStatus = NSMenuItem()
    private let toggle = NSMenuItem(title:"Enable listening",action:#selector(change),keyEquivalent:"")
    private let api = LocalAPI()
    private let mac = MacController()
    private var voiceReviewWork:DispatchWorkItem?
    private var voiceReviewPhrase = ""
    private var sessionActive = true
    private var screenAwake = true
    private let voiceApprovalItem = NSMenuItem(title:"Voice action approvals",action:#selector(changeVoiceApproval),keyEquivalent:"")
    private var job: String?
    private var previous: String?
    private var speakJob: String?
    private var busy = false
    private var submitting = false
    private var polling = false
    private var uncertain = false
    private var snapshot: JSON = [:]
    private var approval: String?
    private var lastDisplay = ""
    private var window: NSWindow!
    private let orb = Orb()
    private let state = NSTextField(labelWithString: "Ready")
    private let activity = NSTextField(wrappingLabelWithString: "")
    private let prompt = NSTextView()
    private let answer = NSTextView()
    private let mode = NSPopUpButton(frame: .zero, pullsDown: false)
    private let speak = NSButton(checkboxWithTitle:"Speak replies",target:nil,action:nil)
    private let finish = NSButton(title:"Finish",target:nil,action:nil)
    private let run = NSButton(title:"Run",target:nil,action:nil)
    private let previewButton = NSButton(title:"Preview image",target:nil,action:nil)
    private let stopButton = NSButton(title:"Stop",target:nil,action:nil)
    private let approveButton = NSButton(title:"Approve exact action…",target:nil,action:nil)
    private let denyButton = NSButton(title:"Decline",target:nil,action:nil)
    private let saveButton = NSButton(title:"Save file…",target:nil,action:nil)
    private let newButton = NSButton(title:"New chat",target:nil,action:nil)

    func applicationDidFinishLaunching(_ notification: Notification) {
        synthesizer.delegate = self
        buildWindow()
        mac.progress = { [weak self] status, detail in
            self?.setStatus(status); self?.activity.stringValue = detail
        }
        mac.completed = { [weak self] message, ok in self?.completeMac(message,ok:ok) }
        mac.reviewVoice = { [weak self] message in
            guard let self=self else { return }
            if self.speak.state == .on { self.speakReply(message) }
            else { self.resumeWake() }
        }
        mac.voiceApprovalsEnabled = UserDefaults.standard.object(forKey:"voiceMacApprovals") == nil || UserDefaults.standard.bool(forKey:"voiceMacApprovals")
        voiceApprovalItem.state = mac.voiceApprovalsEnabled ? .on : .off
        if CommandLine.arguments.contains("--window-check") {
            window.makeKeyAndOrderFront(nil)
            window.contentView?.layoutSubtreeIfNeeded()
            precondition(window.isVisible && prompt.bounds.width > 0 && answer.bounds.height > 0)
            // Exercise the real interrupt entry point without microphone permissions.
            busy=true; submitting=true; capturing=true; approval="stale"
            currentUtterance=AVSpeechUtterance(string:"Reply")
            let before=taskGeneration
            let savedJob=UserDefaults.standard.object(forKey:"voiceJob"), savedRequest=UserDefaults.standard.object(forKey:"voiceRequest")
            recognized("Floki stop",final:false)
            UserDefaults.standard.set(savedJob,forKey:"voiceJob"); UserDefaults.standard.set(savedRequest,forKey:"voiceRequest")
            precondition(taskGeneration == before+1 && !busy && !submitting && !capturing &&
                         approval == nil && currentUtterance == nil && job == nil)
            print("Floki native window, task fields and emergency interruption checked without a microphone")
            DispatchQueue.main.async { NSApp.terminate(nil) }
            return
        }
        MacAppCatalog.shared.start()
        NSWorkspace.shared.notificationCenter.addObserver(self,selector:#selector(macSessionInactive(_:)),name:NSWorkspace.sessionDidResignActiveNotification,object:nil)
        NSWorkspace.shared.notificationCenter.addObserver(self,selector:#selector(macSessionInactive(_:)),name:NSWorkspace.screensDidSleepNotification,object:nil)
        NSWorkspace.shared.notificationCenter.addObserver(self,selector:#selector(macSessionActive(_:)),name:NSWorkspace.sessionDidBecomeActiveNotification,object:nil)
        NSWorkspace.shared.notificationCenter.addObserver(self,selector:#selector(macSessionActive(_:)),name:NSWorkspace.screensDidWakeNotification,object:nil)
        item = NSStatusBar.system.statusItem(withLength:NSStatusItem.variableLength)
        let menu = NSMenu()
        menu.addItem(menuStatus); menu.addItem(.separator())
        let open = NSMenuItem(title:"Show Floki",action:#selector(show),keyEquivalent:"")
        open.target = self; toggle.target = self
        menu.addItem(open); menu.addItem(toggle)
        voiceApprovalItem.target=self; menu.addItem(voiceApprovalItem)
        let permissions = NSMenuItem(title:"Mac permission status…",action:#selector(permissionStatus),keyEquivalent:"")
        permissions.target=self; menu.addItem(permissions)
        let accessibility = NSMenuItem(title:"Enable Accessibility…",action:#selector(accessibilityPermission),keyEquivalent:"")
        accessibility.target=self; menu.addItem(accessibility)
        let visual = NSMenuItem(title:"Enable Mac visual permission…",action:#selector(visualPermission),keyEquivalent:"")
        visual.target=self; menu.addItem(visual)
        let dashboard = NSMenuItem(title:"Open web workspace",action:#selector(openDashboard),keyEquivalent:"")
        dashboard.target = self; menu.addItem(dashboard)
        menu.addItem(withTitle:"Quit Floki",action:#selector(NSApplication.terminate(_:)),keyEquivalent:"q")
        item.menu = menu
        if let stops=UserDefaults.standard.dictionary(forKey:"pendingVoiceStops") as? [String:String] {
            for (key,kind) in stops where validJob(key) {
                if kind == "request" { requestStop("/api/work/voice/stop",body:["request_id":key],key:key) }
                else if kind == "job" { requestStop("/api/work/jobs/\(key)/cancel",body:[:],key:key) }
            }
        }
        if let parent = UserDefaults.standard.string(forKey:"previousVoiceJob"), validJob(parent) {
            previous = parent
        }
        let savedRequest=UserDefaults.standard.string(forKey:"voiceRequest")
        if let saved = UserDefaults.standard.string(forKey:"voiceJob"), validJob(saved),
           pendingStops[saved] == nil, savedRequest.map({pendingStops[$0] == nil}) ?? true {
            job = saved; busy = true
            voiceRequest = UserDefaults.standard.string(forKey:"voiceRequest")
            poll()
        } else if let request = UserDefaults.standard.string(forKey:"voiceRequest"),validJob(request) {
            // A crash during admission may have left an unseen task.
            if pendingStops[request] == nil { self.requestStop("/api/work/voice/stop",body:["request_id":request],key:request) }
            UserDefaults.standard.removeObject(forKey:"voiceRequest")
            UserDefaults.standard.removeObject(forKey:"voiceJob")
        }
        updateControls()
        setStatus("Say “Floki” or type a task")
        if !UserDefaults.standard.bool(forKey:"paused") { change() }
    }

    private func buildWindow() {
        window = NSWindow(contentRect:NSRect(x:0,y:0,width:500,height:625),
                          styleMask:[.titled,.closable,.miniaturizable,.resizable],
                          backing:.buffered,defer:false)
        window.title = "Floki · NeuroOS"
        window.appearance = NSAppearance(named:.darkAqua)
        window.backgroundColor = flokiWindowColor
        window.isReleasedWhenClosed = false
        window.minSize = NSSize(width:440,height:560)
        window.delegate = self
        window.center()
        let root = NSStackView()
        root.orientation = .vertical; root.alignment = .centerX; root.spacing = 10
        root.edgeInsets = NSEdgeInsets(top:12,left:18,bottom:14,right:18)
        let title = NSTextField(labelWithString:"FLOKI")
        title.font = .monospacedSystemFont(ofSize:16,weight:.semibold); title.textColor = mint
        root.addArrangedSubview(title)
        root.addArrangedSubview(orb)
        state.textColor = .secondaryLabelColor; state.alignment = .center
        root.addArrangedSubview(state)
        let promptScroll = editor(prompt, editable:true)
        promptScroll.heightAnchor.constraint(equalToConstant:78).isActive = true
        root.addArrangedSubview(promptScroll)
        mode.addItems(withTitles:["Auto","Web research","Code & terminal","My Mac"])
        mode.toolTip = "Auto recognizes installed app launches. My Mac continues in your selected Mac application."
        configure(finish,#selector(finishCapture)); configure(run,#selector(runTyped))
        configure(stopButton,#selector(stopAction)); configure(newButton,#selector(newChat))
        configure(approveButton,#selector(reviewApproval)); configure(denyButton,#selector(decline))
        configure(saveButton,#selector(saveFile)); configure(previewButton,#selector(previewImage))
        root.addArrangedSubview(row([finish,run,stopButton,newButton]))
        root.addArrangedSubview(row([mode,saveButton,previewButton]))
        let approvalRow = row([approveButton,denyButton])
        root.addArrangedSubview(approvalRow)
        activity.font = .systemFont(ofSize:11); activity.textColor = .secondaryLabelColor
        root.addArrangedSubview(activity)
        let resultScroll = editor(answer,editable:false)
        resultScroll.heightAnchor.constraint(greaterThanOrEqualToConstant:150).isActive = true
        resultScroll.setContentHuggingPriority(.defaultLow,for:.vertical)
        root.addArrangedSubview(resultScroll)
        speak.state = UserDefaults.standard.object(forKey:"speakReplies") == nil ||
            UserDefaults.standard.bool(forKey:"speakReplies") ? .on : .off
        speak.target = self; speak.action = #selector(speechPreference)
        root.addArrangedSubview(speak)
        answer.string = "Say “Floki” followed by a task, or speak after the window opens. Pause when you finish. Review sensitive tool actions here."
        let holder = NSView()
        holder.addSubview(root); root.translatesAutoresizingMaskIntoConstraints = false
        window.contentView = holder
        NSLayoutConstraint.activate([
            root.topAnchor.constraint(equalTo:holder.topAnchor),
            root.bottomAnchor.constraint(equalTo:holder.bottomAnchor),
            root.leadingAnchor.constraint(equalTo:holder.leadingAnchor),
            root.trailingAnchor.constraint(equalTo:holder.trailingAnchor),
            promptScroll.widthAnchor.constraint(equalTo:root.widthAnchor,constant:-36),
            resultScroll.widthAnchor.constraint(equalTo:root.widthAnchor,constant:-36),
            activity.widthAnchor.constraint(equalTo:root.widthAnchor,constant:-36),
        ])
    }

    private func editor(_ view: NSTextView, editable: Bool) -> NSScrollView {
        view.isEditable = editable; view.isRichText = false
        view.isAutomaticTextCompletionEnabled = false
        view.backgroundColor = field; view.textColor = .labelColor
        view.insertionPointColor = mint; view.font = .systemFont(ofSize:13)
        view.textContainerInset = NSSize(width:10,height:8)
        view.isVerticallyResizable = true; view.isHorizontallyResizable = false
        view.autoresizingMask = [.width]; view.textContainer?.widthTracksTextView = true
        let scroll = NSScrollView()
        scroll.documentView = view; scroll.hasVerticalScroller = true
        scroll.borderType = .lineBorder; scroll.drawsBackground = true; scroll.backgroundColor = field
        return scroll
    }
    private func configure(_ button:NSButton,_ action:Selector) { button.target = self; button.action = action }
    private func row(_ views:[NSView]) -> NSStackView {
        let stack = NSStackView(views:views); stack.orientation = .horizontal; stack.spacing = 8
        return stack
    }
    private func setStatus(_ message:String, live:Bool = false) {
        state.stringValue = message; menuStatus.title = message
        item?.button?.title = live ? "Floki •" : "Floki"
        item?.button?.toolTip = message
        toggle.title = enabled ? "Pause listening" : "Enable listening"
        orb.active = live || busy
    }
    private func updateControls() {
        prompt.isEditable = !busy && !submitting
        mode.isEnabled = !busy && !submitting
        finish.isEnabled = capturing && !busy
        run.isEnabled = !busy && !submitting && !uncertain
        stopButton.isEnabled = capturing || busy || submitting || uncertain || currentUtterance != nil
        newButton.isEnabled = !busy && !submitting
        approveButton.isEnabled = approval != nil && !submitting
        denyButton.isEnabled = approval != nil && !submitting
        saveButton.isEnabled = (snapshot["artifacts"] as? [JSON])?.isEmpty == false
        previewButton.isEnabled = snapshot["image"] is JSON
    }

    @objc private func openDashboard() { NSWorkspace.shared.open(URL(string:"http://127.0.0.1:8765/")!) }
    @objc private func show() {
        NSApp.activate(ignoringOtherApps:true); window.deminiaturize(nil); window.makeKeyAndOrderFront(nil)
        if !busy && enabled && permissionGranted && !capturing && !submitting { beginCapture() }
    }
    func applicationShouldHandleReopen(_ sender:NSApplication,hasVisibleWindows flag:Bool) -> Bool {
        show(); return true
    }
    func windowShouldClose(_ sender:NSWindow) -> Bool { sender.orderOut(nil); return false }
    @objc private func speechPreference() {
        UserDefaults.standard.set(speak.state == .on,forKey:"speakReplies")
        if speak.state == .off && currentUtterance != nil { silenceReply(); resumeWake() }
    }

    @objc private func macSessionInactive(_ notification:Notification) {
        if notification.name == NSWorkspace.screensDidSleepNotification { screenAwake=false } else { sessionActive=false }
        if mac.active { stopAction() }
        stopAudio(); silenceReply()
    }
    @objc private func macSessionActive(_ notification:Notification) {
        if notification.name == NSWorkspace.screensDidWakeNotification { screenAwake=true } else { sessionActive=true }
        if sessionActive && screenAwake { resumeWake() }
    }
    @objc private func changeVoiceApproval() {
        guard !mac.active else { return }
        mac.voiceApprovalsEnabled.toggle()
        UserDefaults.standard.set(mac.voiceApprovalsEnabled,forKey:"voiceMacApprovals")
        voiceApprovalItem.state = mac.voiceApprovalsEnabled ? .on : .off
    }
    @objc private func permissionStatus() {
        guard !busy,!submitting else { return }
        let ax = AXIsProcessTrusted()
        let mic = AVCaptureDevice.authorizationStatus(for:.audio) == .authorized
        let speech = SFSpeechRecognizer.authorizationStatus() == .authorized
        let onDevice = recognizer?.supportsOnDeviceRecognition == true
        let visual = CGPreflightScreenCaptureAccess()
        let report = [
            "Accessibility: " + (ax ? "Granted" : "Not granted"),
            "Microphone: " + (mic ? "Granted" : "Not granted"),
            "Speech Recognition: " + (speech ? "Granted" : "Not granted"),
            "On-device speech: " + (onDevice ? "Available" : "Unavailable"),
            "Screen recording: " + (visual ? "Granted" : "Not granted")
        ]
        answer.string=report.joined(separator:"\n") +
            "\n\nUse Floki's menu bar permission actions or System Settings → Privacy & Security. " +
            "If Floki Wake is absent, add this exact app: " + Bundle.main.bundlePath +
            "\nAfter granting permissions, quit and reopen Floki Wake."
        NSApp.activate(ignoringOtherApps:true); window.deminiaturize(nil); window.makeKeyAndOrderFront(nil)
    }
    @objc private func accessibilityPermission() {
        guard !busy,!submitting else { return }
        if !AXIsProcessTrusted() {
            _ = AXIsProcessTrustedWithOptions(["AXTrustedCheckOptionPrompt":true] as CFDictionary)
        }
        permissionStatus()
    }
    @objc private func visualPermission() {
        guard !mac.active else { return }
        if #available(macOS 14.0,*) {
            if CGPreflightScreenCaptureAccess() { setStatus("Visual permission granted") }
            else {
                _ = CGRequestScreenCaptureAccess()
                setStatus("Allow Floki Wake in Screen & System Audio Recording")
            }
        } else { setStatus("Visual control requires macOS 14 or newer") }
    }
    private func stopAudio() {
        voiceReviewWork?.cancel(); voiceReviewWork=nil; voiceReviewPhrase=""
        generation += 1
        silence?.cancel(); idle?.cancel()
        if tapped { engine.stop(); engine.inputNode.removeTap(onBus:0); tapped = false }
        recognition?.cancel(); recognition = nil
    }
    @objc private func change() {
        stopAudio(); capturing = false
        enabled.toggle()
        UserDefaults.standard.set(!enabled,forKey:"paused")
        updateControls()
        guard enabled else { setStatus("Voice paused"); return }
        setStatus("Waiting for speech permission")
        let token = generation
        SFSpeechRecognizer.requestAuthorization { permission in
            DispatchQueue.main.async {
                guard self.generation == token else { return }
                guard permission == .authorized else {
                    self.enabled = false; self.setStatus("Allow Speech Recognition in Privacy & Security"); return
                }
                AVCaptureDevice.requestAccess(for:.audio) { allowed in
                    DispatchQueue.main.async {
                        guard self.generation == token else { return }
                        guard allowed else {
                            self.enabled = false; self.setStatus("Allow Microphone in Privacy & Security"); return
                        }
                        self.permissionGranted = true
                        self.resumeWake()
                    }
                }
            }
        }
    }
    private func resumeWake() {
        stopAudio(); capturing = false; wakeInSession = false
        updateControls()
        guard enabled, permissionGranted, sessionActive, screenAwake else { return }
        if currentUtterance != nil || submitting {
            setStatus(currentUtterance != nil ? "Speaking · say “Floki stop”" : "Starting · say “Floki stop”",live:true)
            listen(); return
        }
        if let challenge=mac.voiceChallenge { setStatus("Say “Floki approve \(challenge)” or cancel",live:true) }
        else { setStatus(busy ? "Working · say “Floki stop” to cancel" :
                         pendingStops.isEmpty ? "Say “Floki”" : "Listening · confirming stop",live:true) }
        listen()
    }
    private func beginCapture() {
        stopAudio(); capturing = true; wakeInSession = false; lastWords = ""
        prompt.string = ""
        setStatus("Listening on-device…",live:true); updateControls()
        listen()
        armIdle()
    }
    private func armIdle() {
        idle?.cancel()
        let token = generation
        let timer = DispatchWorkItem { [weak self] in
            guard let self = self, self.generation == token, self.capturing else { return }
            self.resumeWake()
        }
        idle = timer; DispatchQueue.main.asyncAfter(deadline:.now()+15,execute:timer)
    }
    private func listen() {
        guard enabled, permissionGranted, sessionActive, screenAwake else { return }
        guard let speech = recognizer, speech.supportsOnDeviceRecognition, speech.isAvailable else {
            setStatus("On-device English speech unavailable")
            capturing = false; updateControls()
            retry(after:25); return
        }
        let input = engine.inputNode
        let format = input.outputFormat(forBus:0)
        guard format.sampleRate > 0, format.channelCount > 0 else {
            setStatus("Microphone unavailable"); retry(after:5); return
        }
        let request = SFSpeechAudioBufferRecognitionRequest()
        request.requiresOnDeviceRecognition = true; request.shouldReportPartialResults = true
        request.contextualStrings = ["Floki","WhatsApp","Floki stop","Floki cancel"] + (mac.voiceChallenge.map {["Floki approve "+$0]} ?? [])
        let token = generation
        input.installTap(onBus:0,bufferSize:1024,format:format) { buffer,_ in request.append(buffer) }
        tapped = true
        do { try engine.start() } catch { stopAudio(); retry(after:5); return }
        recognition = speech.recognitionTask(with:request) { result,error in
            let words = result?.bestTranscription.formattedString
            let final = result?.isFinal == true
            DispatchQueue.main.async {
                guard self.generation == token else { return }
                if let words = words { self.recognized(words,final:final) }
                if self.generation == token && (final || error != nil) {
                    if error != nil && self.capturing {
                        self.stopAudio(); self.capturing = false
                        self.setStatus("Speech interrupted · review text and press Run")
                        self.updateControls()
                    } else if self.capturing && !self.prompt.string.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty {
                        self.finishCapture()
                    } else if self.capturing {
                        self.beginCapture()
                    } else { self.retry(after:error == nil ? 0.1 : 2) }
                }
            }
        }
        DispatchQueue.main.asyncAfter(deadline:.now()+50) { [weak self] in
            guard let self = self, self.generation == token else { return }
            if self.capturing { self.finishCapture() } else { self.resumeWake() }
        }
    }
    private func retry(after delay:Double) {
        stopAudio(); let token = generation
        DispatchQueue.main.asyncAfter(deadline:.now()+delay) { [weak self] in
            guard let self = self,self.generation == token,self.enabled else { return }
            self.resumeWake()
        }
    }
    private func recognized(_ words:String,final:Bool) {
        if stopWake(words,active:busy || capturing || submitting || currentUtterance != nil) {
            stopAction(); return
        }
        // While speaking or admitting a request, listen ONLY for emergency stop.
        guard currentUtterance == nil,!submitting else { return }
        if busy {
            guard let remainder=wakeCommand(words) else { voiceReviewWork?.cancel(); voiceReviewPhrase=""; return }
            if mac.active {
                let decision=macVoiceDecision(remainder,challenge:mac.voiceChallenge)
                if decision == false { stopAction(); return }
                if decision == true,mac.voiceApprovalsEnabled,let challenge=mac.voiceChallenge {
                    let phrase=remainder
                    if !final && phrase == voiceReviewPhrase { return }
                    voiceReviewWork?.cancel(); voiceReviewPhrase=phrase
                    let token=generation
                    let work=DispatchWorkItem { [weak self] in
                        guard let self=self,self.generation == token,self.mac.voiceChallenge == challenge else { return }
                        self.stopAudio()
                        _ = self.mac.voiceReview(phrase)
                        self.resumeWake()
                    }
                    voiceReviewWork=work
                    if final { work.perform() } else { DispatchQueue.main.asyncAfter(deadline:.now()+1.2,execute:work) }
                    return
                }
                voiceReviewWork?.cancel(); voiceReviewPhrase=""
                if remainder.lowercased() == "show" { NSApp.activate(ignoringOtherApps:true); window.deminiaturize(nil); window.makeKeyAndOrderFront(nil) }
                return
            }
            if macVoiceDecision(remainder,challenge:nil) == false { stopAction(); return }
            NSApp.activate(ignoringOtherApps:true); window.deminiaturize(nil); window.makeKeyAndOrderFront(nil)
            retry(after:0.4); return
        }
        var command = words
        if !capturing {
            guard let remainder = wakeCommand(words) else { return }
            capturing = true; wakeInSession = true; lastWords = ""; prompt.string = ""
            NSApp.activate(ignoringOtherApps:true); window.deminiaturize(nil); window.makeKeyAndOrderFront(nil)
            setStatus("Listening on-device…",live:true); updateControls(); armIdle()
            command = remainder
        } else if wakeInSession {
            guard let remainder = wakeCommand(words) else { return }
            command = remainder
        }
        command = command.trimmingCharacters(in:.whitespacesAndNewlines)
        guard !command.isEmpty, command != lastWords else {
            if final && !command.isEmpty { finishCapture() }; return
        }
        lastWords = command; prompt.string = command
        idle?.cancel(); silence?.cancel()
        if final { finishCapture(); return }
        let token = generation
        let timer = DispatchWorkItem { [weak self] in
            guard let self = self, self.generation == token,self.capturing else { return }
            self.finishCapture()
        }
        silence = timer; DispatchQueue.main.asyncAfter(deadline:.now()+1.25,execute:timer)
    }
    @objc private func finishCapture() {
        let text = prompt.string.trimmingCharacters(in:.whitespacesAndNewlines)
        if text.isEmpty { resumeWake(); return }
        submit(text)
    }
    @objc private func runTyped() { finishCapture() }
    @objc private func newChat() {
        guard !busy && !submitting else { return }
        taskGeneration += 1; silenceReply()
        previous = nil; job = nil; snapshot = [:]; uncertain = false
        mac.forget(); mode.selectItem(at:0)
        UserDefaults.standard.removeObject(forKey:"voiceJob")
        UserDefaults.standard.removeObject(forKey:"previousVoiceJob")
        prompt.string = ""; answer.string = ""; activity.stringValue = ""
        lastDisplay = ""; resumeWake()
    }
    private func submit(_ text:String) {
        if stopWake(text) || (capturing && macVoiceDecision(text,challenge:nil) == false) { stopAction(); return }
        guard !busy, !submitting, !uncertain,sessionActive,screenAwake else { return }
        guard pendingStops.isEmpty else {
            answer.string = "Waiting for cancellation acknowledgement. Retry when Floki is connected."
            resumeWake(); return
        }
        guard !text.isEmpty, text.count <= 6000 else { setStatus("Speak or type a shorter task"); return }
        taskGeneration += 1; silenceReply()
        let selection = max(0,mode.indexOfSelectedItem)
        let opening = macOpening(text)
        let stages=(selection == 3 || (selection == 0 && opening)) ? macStages(text,apps:installedMacApps(),hasTarget:selection == 3 && mac.hasTarget) : nil
        if selection == 3 || stages != nil {
            guard let stages=stages else {
                answer.string = "Name installed Mac apps exactly (including later app switches), or switch to Auto for web and sandbox tasks. Start with “Floki, open WhatsApp”."
                resumeWake(); return
            }
            stopAudio(); capturing = false; busy = true; job = nil; speakJob = nil
            snapshot = [:]; approval = nil
            mode.selectItem(at:3)
            answer.string = ""; lastDisplay = ""; activity.stringValue = ""
            updateControls(); resumeWake()
            mac.start(text,stages:stages,window:window)
            return
        }
        stopAudio(); capturing = false; submitting = true; updateControls()
        answer.string = ""; activity.stringValue = ""; lastDisplay = ""
        setStatus("Sending task to Floki…")
        let selected = ["auto","web","code"][max(0,mode.indexOfSelectedItem)]
        let request = newVoiceID(), token = taskGeneration
        voiceRequest = request
        UserDefaults.standard.set(request,forKey:"voiceRequest")
        let body:JSON = ["goal":text,"mode":selected,"parent_id":previous.map { $0 as Any } ?? NSNull(),"request_id":request]
        resumeWake()
        api.json("/api/work/voice",body:body) { result in
            guard self.taskGeneration == token else { return } // Stop is durable, even before admission.
            self.submitting = false
            switch result {
            case .failure(let error):
                self.uncertain = (error as? LocalError).map { if case .uncertain = $0 { return true }; return false } ?? false
                self.answer.string = error.localizedDescription
                self.setStatus(self.uncertain ? "Check workspace before retrying" : "Task could not start")
                if !self.uncertain {
                    self.voiceRequest = nil
                    UserDefaults.standard.removeObject(forKey:"voiceRequest")
                }
                self.updateControls(); self.resumeWake()
            case .success(let value):
                guard let id = value["id"] as? String,validJob(id) else {
                    self.uncertain = true; self.setStatus("Task outcome unknown"); self.updateControls(); self.resumeWake(); return
                }
                self.job = id; self.speakJob = id; self.busy = true; self.snapshot = [:]; self.approval = nil
                UserDefaults.standard.set(id,forKey:"voiceJob")
                self.setStatus("Working…"); self.updateControls(); self.resumeWake(); self.poll()
            }
        }
    }
    private func completeMac(_ message:String,ok:Bool) {
        stopAudio(); busy = false; submitting = false; approval = nil
        answer.string = message; lastDisplay = message; activity.stringValue = ""
        setStatus(ok ? "Mac task returned" : "Mac task stopped"); updateControls()
        if speak.state == .on && !message.isEmpty {
            speakReply(message)
        } else { resumeWake() }
    }
    private func poll() {
        guard let id = job,busy,!polling else { return }
        polling = true
        let token = taskGeneration
        api.json("/api/work/jobs/\(id)/native") { result in
            guard self.taskGeneration == token,self.job == id else { return }
            self.polling = false
            switch result {
            case .failure(let error):
                self.setStatus("Reconnecting to Floki…")
                self.activity.stringValue = error.localizedDescription
                if let local = error as? LocalError, case .failed(let message) = local, message == "Invalid job or artifact" {
                    self.busy = false; self.job = nil; self.previous = nil; self.approval = nil; self.speakJob = nil
                    UserDefaults.standard.removeObject(forKey:"voiceJob")
                    UserDefaults.standard.removeObject(forKey:"voiceRequest")
                    self.voiceRequest=nil
                    UserDefaults.standard.removeObject(forKey:"previousVoiceJob")
                    self.setStatus("Objective no longer available"); self.updateControls()
                    self.resumeWake(); return
                }
            case .success(let value):
                self.render(value)
                if value["terminal"] as? Bool == true { return }
            }
            DispatchQueue.main.asyncAfter(deadline:.now()+0.35) { [weak self] in
                guard let self=self,self.taskGeneration == token else { return }
                self.poll()
            }
        }
    }
    private func render(_ data:JSON) {
        snapshot = data
        let status = data["status"] as? String ?? "unknown"
        let terminal = data["terminal"] as? Bool == true
        let raw = data["answer"] as? String ?? ""
        let sources = (data["sources"] as? [JSON] ?? []).map {
            "\($0["title"] as? String ?? "Source")\n\($0["url"] as? String ?? "")"
        }
        let content = raw + (sources.isEmpty ? "" : "\n\nSources\n" + sources.joined(separator:"\n\n"))
        if content != lastDisplay { answer.string = content; lastDisplay = content; answer.scrollToEndOfDocument(nil) }
        activity.stringValue = (data["activity"] as? [String] ?? []).suffix(2).joined(separator:" · ")
        approval = status == "awaiting_approval" ? (data["pending"] as? JSON)?["id"] as? String : nil
        setStatus(["answered":"Answered","delivered":"Verified delivery","reported_done":"Reported complete · unverified",
                   "awaiting_approval":"Review required","queued":"Queued","running":"Working…",
                   "cancel_requested":"Stopping…","blocked":"Blocked","failed":"Failed","cancelled":"Stopped",
                   "interrupted":"Interrupted","paused":"Paused"][status] ?? status)
        if terminal {
            stopAudio()
            busy = false; previous = job; approval = nil
            UserDefaults.standard.removeObject(forKey:"voiceJob")
            UserDefaults.standard.removeObject(forKey:"voiceRequest"); voiceRequest=nil
            UserDefaults.standard.set(previous,forKey:"previousVoiceJob")
            let shouldSpeak = job != nil && speakJob == job
            speakJob = nil
            if shouldSpeak && speak.state == .on && ["answered","delivered","reported_done"].contains(status) && !raw.isEmpty {
                speakReply(raw)
            } else { resumeWake() }
        }
        updateControls()
    }
    private func silenceReply() {
        currentUtterance=nil
        if synthesizer.isSpeaking { synthesizer.stopSpeaking(at:.immediate) }
    }
    private func speakReply(_ text:String) {
        silenceReply()
        let utterance=AVSpeechUtterance(string:speechWithoutWakeWord(String(text.prefix(1800))))
        currentUtterance=utterance
        resumeWake() // An interrupt-only microphone stays active during TTS.
        synthesizer.speak(utterance)
    }
    func speechSynthesizer(_ synthesizer:AVSpeechSynthesizer,didFinish utterance:AVSpeechUtterance) {
        DispatchQueue.main.async {
            guard self.currentUtterance === utterance else { return }
            self.currentUtterance=nil; self.resumeWake()
        }
    }
    func speechSynthesizer(_ synthesizer:AVSpeechSynthesizer,didCancel utterance:AVSpeechUtterance) {
        speechSynthesizer(synthesizer,didFinish:utterance)
    }
    private func mutate(_ path:String,body:JSON) {
        guard let id = job,!submitting, busy else { return }
        let token=taskGeneration
        submitting = true; updateControls()
        api.json("/api/work/jobs/\(id)/"+path,body:body) { result in
            guard self.taskGeneration == token,self.job == id else { return }
            self.submitting = false
            if case .failure(let error) = result { self.activity.stringValue = error.localizedDescription }
            self.updateControls(); self.resumeWake(); self.poll()
        }
    }
    private func requestStop(_ path:String,body:JSON,key:String,attempt:Int=0) {
        pendingStops[key] = path == "/api/work/voice/stop" ? "request" : "job"
        UserDefaults.standard.set(pendingStops,forKey:"pendingVoiceStops")
        api.json(path,body:body) { result in
            switch result {
            case .success:
                self.pendingStops.removeValue(forKey:key)
                UserDefaults.standard.set(self.pendingStops,forKey:"pendingVoiceStops")
                if self.pendingStops.isEmpty,!self.busy,!self.submitting {
                    self.activity.stringValue = "Stop acknowledged. Already dispatched effects cannot be undone."
                    if !self.capturing,self.currentUtterance == nil { self.setStatus("Say “Floki”",live:self.enabled) }
                }
            case .failure:
                if attempt == 0 {
                    self.activity.stringValue = "Stop sent locally; reconnecting to confirm server cancellation."
                }
                // Stop requests are idempotent; never retry a task or its input.
                DispatchQueue.main.asyncAfter(deadline:.now()+min(10.0,pow(2.0,Double(min(attempt,4))))) {
                    self.requestStop(path,body:body,key:key,attempt:min(attempt+1,4))
                }
            }
        }
    }
    @objc private func stopAction() {
        let id=job, request=voiceRequest, needsCancel=busy || submitting || uncertain
        taskGeneration += 1
        stopAudio(); silenceReply()
        mac.cancel(notify:false)
        approval=nil
        if let sheet=window.attachedSheet { window.endSheet(sheet,returnCode:.cancel) }
        job=nil; voiceRequest=nil; speakJob=nil; approval=nil
        busy=false; submitting=false; polling=false; uncertain=false; capturing=false
        snapshot=[:]; prompt.string=""; lastWords=""
        answer.string="Stopped. Listening for your next command."
        lastDisplay=answer.string
        activity.stringValue=""
        if needsCancel {
            if let request=request { requestStop("/api/work/voice/stop",body:["request_id":request],key:request) }
            else if let id=id { requestStop("/api/work/jobs/\(id)/cancel",body:[:],key:id) }
        }
        UserDefaults.standard.removeObject(forKey:"voiceJob")
        UserDefaults.standard.removeObject(forKey:"voiceRequest")
        resumeWake()
    }
    @objc private func reviewApproval() {
        guard let exact = approval,let proposal = snapshot["pending"] as? JSON,
              let call = proposal["call"] as? JSON,
              let data = try? JSONSerialization.data(withJSONObject:call,options:[.prettyPrinted,.sortedKeys]),
              let text = String(data:data,encoding:.utf8) else { return }
        let alert = NSAlert()
        alert.messageText = "Review this exact tool action"; alert.informativeText = "Approve only if the target and arguments match your request."
        alert.addButton(withTitle:"Cancel"); alert.addButton(withTitle:"Approve")
        let view = NSTextView(frame:NSRect(x:0,y:0,width:400,height:250))
        view.string = text; view.isEditable = false; view.font = .monospacedSystemFont(ofSize:12,weight:.regular)
        let scroll = NSScrollView(frame:view.frame); scroll.documentView = view; scroll.hasVerticalScroller = true
        alert.accessoryView = scroll
        alert.beginSheetModal(for:window) { response in
            if response == .alertSecondButtonReturn && self.approval == exact && self.busy {
                self.mutate("approve",body:["allowed":true,"approval_id":exact])
            }
        }
    }
    @objc private func decline() {
        if let exact = approval { mutate("approve",body:["allowed":false,"approval_id":exact]) }
    }
    @objc private func previewImage() {
        guard let id = job, let file = snapshot["image"] as? JSON,
              let name = file["name"] as? String, let hash = file["sha256"] as? String,
              let escaped = name.addingPercentEncoding(withAllowedCharacters:.alphanumerics.union(CharacterSet(charactersIn:"-._"))) else { return }
        api.data("/api/work/jobs/\(id)/files/\(escaped)") { result in
            do {
                let bytes = try result.get()
                let actual = SHA256.hash(data:bytes).map { String(format:"%02x",$0) }.joined()
                guard actual == hash, let image = NSImage(data:bytes) else { throw LocalError.invalid }
                let view = NSImageView(frame:NSRect(x:0,y:0,width:420,height:300))
                view.image = image; view.imageScaling = .scaleProportionallyUpOrDown
                let alert = NSAlert(); alert.messageText = name; alert.accessoryView = view
                alert.addButton(withTitle:"Close"); alert.beginSheetModal(for:self.window,completionHandler:nil)
            } catch { self.activity.stringValue = error.localizedDescription }
        }
    }
    @objc private func saveFile() {
        guard let id = job,let files = snapshot["artifacts"] as? [JSON],!files.isEmpty else { return }
        let alert = NSAlert(); alert.messageText = "Save a Floki artifact"
        let choose = NSPopUpButton(frame:NSRect(x:0,y:0,width:360,height:26))
        choose.addItems(withTitles:files.map { $0["name"] as? String ?? "" })
        alert.accessoryView = choose; alert.addButton(withTitle:"Choose"); alert.addButton(withTitle:"Cancel")
        alert.beginSheetModal(for:window) { response in
            guard response == .alertFirstButtonReturn,choose.indexOfSelectedItem >= 0,
                  let name = files[choose.indexOfSelectedItem]["name"] as? String,
                  let hash = files[choose.indexOfSelectedItem]["sha256"] as? String,
                  let escaped = name.addingPercentEncoding(withAllowedCharacters:.alphanumerics.union(CharacterSet(charactersIn:"-._"))) else { return }
            let save = NSSavePanel(); save.nameFieldStringValue = name
            save.beginSheetModal(for:self.window) { response in
                guard response == .OK,let destination = save.url else { return }
                self.api.data("/api/work/jobs/\(id)/files/\(escaped)") { result in
                    do {
                        let bytes = try result.get()
                        let actual = SHA256.hash(data:bytes).map { String(format:"%02x",$0) }.joined()
                        guard actual == hash else { throw LocalError.failed("File changed. Refresh and choose it again.") }
                        try bytes.write(to:destination,options:.atomic)
                        self.activity.stringValue = "Saved "+name
                    } catch { self.activity.stringValue = error.localizedDescription }
                }
            }
        }
    }
    func applicationWillTerminate(_ notification:Notification) { mac.cancel(); stopAudio(); synthesizer.stopSpeaking(at:.immediate) }
}

let app = NSApplication.shared
let delegate = Wake()
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
