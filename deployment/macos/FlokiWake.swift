import AppKit
import AVFoundation
import Speech

// A local wake event can only reveal the fixed dashboard. Never send a prompt.
func heardFloki(_ text: String) -> Bool {
    text.lowercased().split(whereSeparator: { !$0.isLetter && !$0.isNumber }).last == "floki"
}

let focusScript = """
tell application "Safari"
    activate
    repeat with w in windows
        repeat with t in tabs of w
            if URL of t is "http://127.0.0.1:8765/" then
                set current tab of w to t
                set miniaturized of w to false
                set index of w to 1
                return
            end if
        end repeat
    end repeat
    make new document with properties {URL:"http://127.0.0.1:8765/"}
end tell
"""

if CommandLine.arguments.contains("--self-test") {
    precondition(heardFloki("Floki!") && heardFloki("Hello, FLOKI"))
    precondition(!heardFloki("flocking") && !heardFloki("Floki send mail"))
    precondition(!heardFloki("superfloki") && !heardFloki(""))
    var error: NSDictionary?
    let script = NSAppleScript(source: focusScript)!
    precondition(script.compileAndReturnError(&error), String(describing: error))
    print("Wake matching and Safari script compilation passed")
    exit(0)
}

final class Wake: NSObject, NSApplicationDelegate {
    private let engine = AVAudioEngine()
    private let recognizer = SFSpeechRecognizer(locale: Locale(identifier: "en-US"))
    private var task: SFSpeechRecognitionTask?
    private var generation = 0
    private var tapped = false
    private var enabled = false
    private var item: NSStatusItem!
    private let status = NSMenuItem()
    private let toggle = NSMenuItem(title: "Enable listening", action: #selector(change), keyEquivalent: "")

    func applicationDidFinishLaunching(_ notification: Notification) {
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        let menu = NSMenu()
        menu.addItem(status)
        menu.addItem(.separator())
        let open = NSMenuItem(title: "Show Floki", action: #selector(show), keyEquivalent: "")
        open.target = self
        toggle.target = self
        menu.addItem(open)
        menu.addItem(toggle)
        menu.addItem(withTitle: "Quit Floki Wake", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        item.menu = menu
        setStatus("Listening paused")
        if !UserDefaults.standard.bool(forKey: "paused") { change() }
    }

    private func setStatus(_ message: String, live: Bool = false) {
        status.title = message
        item.button?.title = live ? "Floki •" : "Floki"
        item.button?.toolTip = message
        toggle.title = enabled ? "Pause listening" : "Enable listening"
    }

    @objc private func show() {
        var error: NSDictionary?
        NSAppleScript(source: focusScript)?.executeAndReturnError(&error)
        if error != nil {
            NSWorkspace.shared.open(URL(string: "http://127.0.0.1:8765/")!)
        }
    }

    private func stop() {
        generation += 1
        if tapped {
            engine.stop()
            engine.inputNode.removeTap(onBus: 0)
            tapped = false
        }
        task?.cancel()
        task = nil
    }

    @objc private func change() {
        stop()
        enabled.toggle()
        UserDefaults.standard.set(!enabled, forKey: "paused")
        guard enabled else { setStatus("Listening paused"); return }
        setStatus("Waiting for permission")
        let token = generation
        SFSpeechRecognizer.requestAuthorization { permission in
            DispatchQueue.main.async {
                guard self.generation == token else { return }
                guard permission == .authorized else {
                    self.enabled = false
                    self.setStatus("Allow Speech Recognition in Privacy & Security")
                    return
                }
                AVCaptureDevice.requestAccess(for: .audio) { allowed in
                    DispatchQueue.main.async {
                        guard self.generation == token else { return }
                        guard allowed else {
                            self.enabled = false
                            self.setStatus("Allow Microphone in Privacy & Security")
                            return
                        }
                        self.listen()
                    }
                }
            }
        }
    }

    private func retry(_ message: String, after delay: Double) {
        stop()
        setStatus(message)
        let token = generation
        DispatchQueue.main.asyncAfter(deadline: .now() + delay) { [weak self] in
            guard let self = self, self.generation == token, self.enabled else { return }
            self.listen()
        }
    }

    private func listen() {
        guard let speech = recognizer, speech.supportsOnDeviceRecognition, speech.isAvailable else {
            retry("On-device English speech unavailable", after: 30)
            return
        }
        let input = engine.inputNode
        let format = input.outputFormat(forBus: 0)
        guard format.sampleRate > 0, format.channelCount > 0 else {
            retry("Waiting for microphone", after: 5)
            return
        }
        let request = SFSpeechAudioBufferRecognitionRequest()
        request.requiresOnDeviceRecognition = true
        request.shouldReportPartialResults = true
        request.contextualStrings = ["Floki"]
        let token = generation
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in
            request.append(buffer)
        }
        tapped = true
        do { try engine.start() } catch {
            retry("Microphone unavailable", after: 5)
            return
        }
        task = speech.recognitionTask(with: request) { result, error in
            let matched = result.map { heardFloki($0.bestTranscription.formattedString) } ?? false
            let finished = result?.isFinal == true
            DispatchQueue.main.async {
                guard self.generation == token else { return }
                if matched {
                    self.retry("Opening Floki", after: 2)
                    self.show()
                } else if finished || error != nil {
                    self.retry("Restarting local recognition", after: error == nil ? 0.2 : 3)
                }
            }
        }
        setStatus("Listening locally for Floki", live: true)
        DispatchQueue.main.asyncAfter(deadline: .now() + 50) { [weak self] in
            guard let self = self, self.generation == token else { return }
            self.retry("Refreshing local recognition", after: 0.1)
        }
    }

    func applicationWillTerminate(_ notification: Notification) { stop() }
}

let app = NSApplication.shared
let delegate = Wake()
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
