import AppKit
import ApplicationServices

struct InstalledMacApp {
    let name: String
    let url: URL
    let identifier: String
    let aliases: [String]
}

struct MacLaunch {
    let app: InstalledMacApp
    let task: String
}

// Never interpret model output, a shell command, or a URL as an application path.
func macLaunch(_ goal: String, apps: [InstalledMacApp]) -> MacLaunch? {
    guard let prefix = goal.range(of: #"^\s*(?:open|launch|start|switch to)\s+"#, options:[.regularExpression,.caseInsensitive]) else { return nil }
    let request = String(goal[prefix.upperBound...]).trimmingCharacters(in: .whitespacesAndNewlines)
    var matches: [(InstalledMacApp, String, Int)] = []
    for app in apps {
        for name in [app.name] + app.aliases where !name.isEmpty {
            guard let start = request.range(of:name, options:[.anchored,.caseInsensitive]) else { continue }
            let suffix = String(request[start.upperBound...])
            guard suffix.isEmpty || suffix.first?.isWhitespace == true || [",",".","!","?"].contains(String(suffix.prefix(1))) else { continue }
            let rest = suffix.trimmingCharacters(in:.whitespacesAndNewlines)
            if rest.isEmpty || [".","!","?"].contains(rest) { matches.append((app,"",name.count)); continue }
            if let separator = rest.range(of:#"^(?:,\s*(?:and\s+|then\s+)?|and\s+|then\s+|to\s+)"#,options:[.regularExpression,.caseInsensitive]) {
                let task = String(rest[separator.upperBound...]).trimmingCharacters(in:.whitespacesAndNewlines)
                if !task.isEmpty { matches.append((app,task,name.count)) }
            }
        }
    }
    guard let longest = matches.map({$0.2}).max() else { return nil }
    let best = matches.filter {$0.2 == longest}
    guard Set(best.map {$0.0.url.standardizedFileURL.path}).count == 1, let match = best.first else { return nil }
    return MacLaunch(app:match.0,task:match.1)
}

func installedMacApps() -> [InstalledMacApp] {
    let fm = FileManager.default
    let roots = ["/Applications","/Applications/Utilities","/System/Applications","/System/Applications/Utilities",
                 fm.homeDirectoryForCurrentUser.appendingPathComponent("Applications").path]
    func children(_ url:URL) -> [URL] {
        (try? fm.contentsOfDirectory(at:url,includingPropertiesForKeys:[.isDirectoryKey,.isSymbolicLinkKey],options:[.skipsHiddenFiles])) ?? []
    }
    let top = roots.flatMap { children(URL(fileURLWithPath:$0)) }
    var urls = top
    for folder in top.prefix(300) where folder.pathExtension.isEmpty {
        if let info = try? folder.resourceValues(forKeys:[.isDirectoryKey,.isSymbolicLinkKey]), info.isDirectory == true,info.isSymbolicLink != true {
            urls.append(contentsOf:children(folder).prefix(300))
        }
    }
    urls.append(contentsOf:NSWorkspace.shared.runningApplications.filter {$0.activationPolicy == .regular}.compactMap {$0.bundleURL})
    if let finder = NSWorkspace.shared.urlForApplication(withBundleIdentifier:"com.apple.finder") { urls.append(finder) }
    var seen = Set<String>()
    return urls.compactMap { url in
        guard url.pathExtension.lowercased() == "app", seen.insert(url.standardizedFileURL.path).inserted,
              let bundle = Bundle(url:url), let id = bundle.bundleIdentifier, id != "com.neuroos.floki.wake" else { return nil }
        let filename = url.deletingPathExtension().lastPathComponent
        let name = (bundle.object(forInfoDictionaryKey:"CFBundleDisplayName") as? String) ?? filename
        let shortcuts = ["com.google.Chrome":["Chrome"],"com.microsoft.edgemac":["Edge"],
                         "com.microsoft.VSCode":["VS Code","Visual Studio Code"],"com.apple.systempreferences":["System Settings","System Preferences"]]
        return InstalledMacApp(name:name,url:url,identifier:id,aliases:[filename] + (shortcuts[id] ?? []))
    }
}

private let sensitive = #"(?i)\b(passwords?|passcodes?|passphrases?|credentials?|private keys?|recovery (?:keys?|phrases?|codes?)|one.time (?:codes?|passwords?)|verification codes?|security codes?|otp|credit cards?|cvv|keychain|payment|checkout|purchase|unlock|authentication|touch id)\b"#
func macSensitive(_ value:String) -> Bool { value.range(of:sensitive,options:.regularExpression) != nil }
func macRestrictedApp(_ id:String) -> Bool {
    let value = id.lowercased()
    return ["terminal","iterm","warp","hyper","keychain","password","1password","bitwarden","lastpass","keepass","authenticator",
            "systempreferences","systemsettings","securityagent","installer","migrationassistant","screensharing","remote desktop",
            "scripteditor","automator","shortcuts","console","activitymonitor","diskutility","neuroos.floki","apple.dt.","vscode","vscodium"]
        .contains(where:{value.contains($0)})
}

struct MacProposal {
    let action:String
    let element:Int?
    let text:String
    init?(_ value:JSON) {
        guard let action = value["action"] as? String else { return nil }
        self.action = action
        text = value["text"] as? String ?? ""
        element = value["element"] as? Int
        let keys = Set(value.keys)
        switch action {
        case "finish","blocked":
            guard keys == ["action","text"], !text.isEmpty, text.count <= 3000 else { return nil }
        case "press","scroll_up","scroll_down":
            guard keys == ["action","element"], let id = element,(1...64).contains(id) else { return nil }
        case "set_text":
            guard keys == ["action","element","text"], let id = element,(1...64).contains(id),
                  value["text"] is String, text.count <= 4000, !text.contains("\0") else { return nil }
        default: return nil
        }
    }
}

// Automatically execute only a narrow set of predictable, reversible actions.
// All other supported mutations require exact, user-present approval.
func macAutomatic(bundle:String,role:String,label:String,current:String,proposal:MacProposal) -> Bool {
    if bundle == "com.apple.calculator", role == "AXButton", proposal.action == "press" {
        return ["0","1","2","3","4","5","6","7","8","9","+","−","-","×","÷","=",".","±","%","AC","C",
                "Add","Subtract","Multiply","Divide","Equals","Decimal Point","All Clear","Clear"].contains(label)
    }
    if bundle == "com.apple.TextEdit", proposal.action == "set_text", role == "AXTextArea", current.isEmpty {
        return true
    }
    return false
}

private func ax(_ element:AXUIElement,_ key:String) -> CFTypeRef? {
    var result:CFTypeRef?
    guard AXUIElementCopyAttributeValue(element,key as CFString,&result) == .success else { return nil }
    return result
}
private func axElement(_ element:AXUIElement,_ key:String) -> AXUIElement? {
    guard let result = ax(element,key), CFGetTypeID(result) == AXUIElementGetTypeID() else { return nil }
    return (result as! AXUIElement)
}
private func axString(_ element:AXUIElement,_ key:String) -> String {
    let raw = ax(element,key)
    return raw as? String ?? (raw as? NSNumber)?.stringValue ?? ""
}
private func clip(_ s:String,_ count:Int) -> String { String(s.unicodeScalars.prefix(count)) }

private struct MacElement {
    let ref:AXUIElement
    let role:String
    let label:String
    let value:String
    let actions:[String]
    func json(_ id:Int) -> JSON {
        ["id":id,"role":clip(role,80),"label":clip(label,180),"value":clip(value,300),"actions":actions]
    }
    func matches(_ other:MacElement) -> Bool {
        CFEqual(ref,other.ref) && role == other.role && label == other.label && value == other.value && actions == other.actions
    }
}
private struct MacObservation {
    let window:AXUIElement
    let title:String
    let elements:[MacElement]
}
private enum MacFailure:LocalizedError {
    case message(String)
    var errorDescription:String? { if case .message(let value) = self { return value }; return nil }
}

private func macObserve(_ app:NSRunningApplication) throws -> MacObservation {
    guard AXIsProcessTrusted(), !app.isTerminated, let bundle = app.bundleIdentifier, !macRestrictedApp(bundle) else {
        throw MacFailure.message("Accessibility is not available for this app.")
    }
    let root = AXUIElementCreateApplication(app.processIdentifier)
    AXUIElementSetMessagingTimeout(root,0.25)
    guard let window = axElement(root,"AXFocusedWindow") ?? axElement(root,"AXMainWindow") else {
        throw MacFailure.message("No accessible app window. Open a document or window and try again.")
    }
    let title = axString(window,"AXTitle")
    guard !macSensitive(title) else { throw MacFailure.message("Sensitive window excluded from Mac control.") }
    var result:[MacElement] = []
    var visited:[AXUIElement] = []
    let deadline = Date().addingTimeInterval(1.8)
    // Breadth-first scan of the focused window and app menu. No all-app screen capture.
    var queue:[AXUIElement] = [window]
    if let menu = axElement(root,"AXMenuBar") { queue.append(menu) }
    var index = 0
    while index < queue.count && result.count < 64 && visited.count < 300 && Date() < deadline {
        let ref = queue[index]; index += 1
        if visited.contains(where:{ CFEqual($0,ref) }) { continue }
        visited.append(ref)
        var pid:pid_t = 0
        guard AXUIElementGetPid(ref,&pid) == .success, pid == app.processIdentifier else { continue }
        let role = axString(ref,"AXRole"), subrole = axString(ref,"AXSubrole")
        let label = ["AXTitle","AXDescription","AXHelp","AXPlaceholderValue"].lazy.map { axString(ref,$0) }.first(where:{!$0.isEmpty}) ?? ""
        guard !role.isEmpty, !role.contains("Secure"), !subrole.contains("Secure"), !macSensitive(label) else { continue }
        let axValue = ax(ref,"AXValue")
        let editableValue = axValue as? String
        let rawValue = editableValue ?? (axValue as? NSNumber)?.stringValue ?? ""
        let value = macSensitive(rawValue) ? "" : rawValue
        let safeValue = !macSensitive(rawValue)
        let enabled = (ax(ref,"AXEnabled") as? Bool) != false
        var actions:[String] = []
        var names:CFArray?
        if enabled && safeValue && label.unicodeScalars.count <= 180 && rawValue.unicodeScalars.count <= 4000 {
            if AXUIElementCopyActionNames(ref,&names) == .success, let names = names as? [String] {
                if names.contains("AXPress"), !label.isEmpty,
                   ["AXButton","AXMenuBarItem","AXMenuItem","AXCheckBox","AXRadioButton","AXPopUpButton","AXTab","AXLink","AXDisclosureTriangle"].contains(role) { actions.append("press") }
                if role == "AXScrollBar" {
                    if names.contains("AXIncrement") { actions.append("scroll_down") }
                    if names.contains("AXDecrement") { actions.append("scroll_up") }
                }
            }
            var settable = DarwinBoolean(false)
            if ["AXTextField","AXTextArea","AXComboBox"].contains(role),editableValue != nil,rawValue.unicodeScalars.count <= 4000,
               AXUIElementIsAttributeSettable(ref,"AXValue" as CFString,&settable) == .success,settable.boolValue {
                actions.append("set_text")
            }
        }
        // Do not retain huge document values or allow replacing text we couldn't inspect.
        if !actions.isEmpty || (!label.isEmpty && !["AXWindow","AXGroup","AXMenu","AXMenuBar"].contains(role)) || !value.isEmpty {
            result.append(MacElement(ref:ref,role:role,label:clip(label,180),value:clip(value,4000),actions:actions))
        }
        if queue.count < 300 {
            var children:CFArray?
            if AXUIElementCopyAttributeValues(ref,"AXChildren" as CFString,0,48,&children) == .success,
               let children = children as? [AXUIElement] { queue.append(contentsOf:children.prefix(300-queue.count)) }
        }
    }
    return MacObservation(window:window,title:clip(title,200),elements:result)
}

final class MacController {
    private let api = LocalAPI()
    private var generation = 0
    private var app:NSRunningApplication?
    private var goal = ""
    private var history:[String] = []
    private var approval:((Bool)->Void)?
    private weak var sheet:NSWindow?
    private weak var panel:NSWindow?
    private var ticks = 0
    private var directAction = false
    private(set) var active = false
    var progress:((String,String)->Void)?
    var completed:((String,Bool)->Void)?
    var hasTarget:Bool { app != nil && app?.isTerminated == false }
    func forget() { if !active { app = nil } }
    func cancel() { if active { end("Stopped. Changes already made in the app remain.",false) } }
    private func end(_ message:String,_ success:Bool) {
        generation += 1; active = false; approval = nil
        if let sheet = sheet, let parent = sheet.sheetParent { parent.endSheet(sheet,returnCode:.cancel) }
        sheet = nil
        completed?(message,success)
    }
    func start(_ instruction:String,launch:MacLaunch?,window:NSWindow) {
        guard !active else { return }
        active = true; generation += 1; let token = generation
        history = []; ticks = 0; directAction = false; panel = window
        goal = launch?.task ?? instruction
        if let launch = launch {
            app = nil
            progress?("Opening \(launch.app.name)…","Launching the installed Mac application.")
            let options = NSWorkspace.OpenConfiguration()
            options.activates = true
            NSWorkspace.shared.openApplication(at:launch.app.url,configuration:options) { running,error in
                DispatchQueue.main.async {
                    guard self.active,self.generation == token else { return }
                    guard error == nil,let running = running,!running.isTerminated,running.bundleIdentifier == launch.app.identifier,
                          running.bundleURL?.resolvingSymlinksInPath().path == launch.app.url.resolvingSymlinksInPath().path else {
                        self.end("Could not verify that \(launch.app.name) opened.",false); return
                    }
                    self.app = running
                    if self.goal.isEmpty { self.end("Opened \(running.localizedName ?? launch.app.name). You can ask me what to do next in My Mac mode.",true); return }
                    DispatchQueue.main.asyncAfter(deadline:.now()+0.45) { self.begin(token) }
                }
            }
        } else { begin(token) }
    }
    private func begin(_ token:Int) {
        guard active,generation == token else { return }
        guard let app = app,!app.isTerminated,let bundle = app.bundleIdentifier else { end("Choose an installed app first: open Calculator, for example.",false); return }
        guard !macRestrictedApp(bundle) else { end("Opened the app, but its sensitive controls are outside Floki’s desktop permissions.",false); return }
        if !AXIsProcessTrusted() {
            // Native macOS permission prompt; never modify or bypass TCC.
            let options = ["AXTrustedCheckOptionPrompt":true] as CFDictionary
            _ = AXIsProcessTrustedWithOptions(options)
            end("Enable Floki Wake in System Settings → Privacy & Security → Accessibility, then repeat your task. App launching works without this permission.",false)
            return
        }
        next(token)
    }
    private func next(_ token:Int) {
        guard active,generation == token,let app = app else { return }
        guard ticks < 12 else { end("Reached the 12-action safety limit. Review the app and give the next instruction.\n" + history.joined(separator:"\n"),false); return }
        progress?("Inspecting \(app.localizedName ?? "app")…",history.suffix(3).joined(separator:"\n"))
        let observation:MacObservation
        do { observation = try macObserve(app) } catch { end(error.localizedDescription,false); return }
        guard !observation.elements.isEmpty else { end("No readable controls in the selected window. This app may not expose Accessibility elements.",false); return }
        if ticks == 0 {
            if let prefix = goal.range(of:#"^(?:click|press|select)\s+"#,options:[.regularExpression,.caseInsensitive]) {
                let label = String(goal[prefix.upperBound...]).trimmingCharacters(in:.whitespacesAndNewlines)
                let candidates = observation.elements.enumerated().filter { $0.element.actions.contains("press") && $0.element.label.caseInsensitiveCompare(label) == .orderedSame }
                if candidates.count == 1, let match = candidates.first, let p = MacProposal(["action":"press","element":match.offset+1]) {
                    directAction = true; review(p,match.element,observation,app,token); return
                }
            }
            if let prefix = goal.range(of:#"^(?:type|enter)\s+"#,options:[.regularExpression,.caseInsensitive]) {
                let content = String(goal[prefix.upperBound...])
                let candidates = observation.elements.enumerated().filter { $0.element.actions.contains("set_text") }
                if candidates.count == 1, let match = candidates.first, let p = MacProposal(["action":"set_text","element":match.offset+1,"text":content]) {
                    directAction = true; review(p,match.element,observation,app,token); return
                }
            }
        }
        let body:JSON = ["goal":goal,"app":clip(app.localizedName ?? "Mac app",200),"window":observation.title,
                         "elements":observation.elements.enumerated().map { $0.element.json($0.offset+1) },"history":history]
        progress?("Planning next Mac action…",history.suffix(3).joined(separator:"\n"))
        api.json("/api/work/mac-plan",body:body) { result in
            guard self.active,self.generation == token else { return }
            switch result {
            case .failure(let error): self.end("Mac planning stopped. \(error.localizedDescription)\n" + self.history.joined(separator:"\n"),false)
            case .success(let data):
                guard let proposal = MacProposal(data) else { self.end("Invalid Mac action. Nothing dispatched.",false); return }
                if proposal.action == "finish" || proposal.action == "blocked" {
                    self.end((proposal.action == "finish" ? "App observation (review the result):\n" : "Task stopped:\n") + proposal.text + (self.history.isEmpty ? "" : "\n\nAction receipts:\n" + self.history.joined(separator:"\n")),proposal.action == "finish")
                    return
                }
                guard let id = proposal.element,observation.elements.indices.contains(id-1) else { self.end("Invalid control. Nothing dispatched.",false); return }
                let element = observation.elements[id-1]
                guard element.actions.contains(proposal.action) else { self.end("Control does not support the proposed action.",false); return }
                self.review(proposal,element,observation,app,token)
            }
        }
    }
    private func review(_ proposal:MacProposal,_ element:MacElement,_ observation:MacObservation,_ app:NSRunningApplication,_ token:Int) {
        let perform: (Bool)->Void = { allowed in
            guard self.active,self.generation == token else { return }
            self.approval = nil
            if allowed { self.dispatch(proposal,element,observation,app,token) }
            else { self.end("Action declined. No additional changes made.",false) }
        }
        let textIntent = goal.range(of:#"\b(write|type|enter|draft|create|insert|compose)\b"#,options:[.regularExpression,.caseInsensitive]) != nil
        if (proposal.action != "set_text" || textIntent) &&
            macAutomatic(bundle:app.bundleIdentifier ?? "",role:element.role,label:element.label,current:element.value,proposal:proposal) {
            perform(true); return
        }
        guard let panel = panel else { end("Review window unavailable.",false); return }
        progress?("Mac action requires approval","Review the exact app and control before proceeding.")
        let alert = NSAlert()
        alert.messageText = "Approve this Mac action?"
        alert.informativeText = "\(app.localizedName ?? "App") · \(observation.title)\nOnly approve if the control and action match your request."
        alert.addButton(withTitle:"Cancel")
        alert.addButton(withTitle:"Approve")
        let view = NSTextView(frame:NSRect(x:0,y:0,width:390,height:190))
        view.isEditable = false; view.font = .monospacedSystemFont(ofSize:12,weight:.regular)
        view.string = "\(proposal.action == "set_text" ? "Replace entire field" : proposal.action) · \(element.role)\n\(element.label)\n" + (proposal.action == "set_text" ? "\nNew text:\n"+proposal.text : "")
        let scroll = NSScrollView(frame:view.frame); scroll.documentView = view; scroll.hasVerticalScroller = true
        alert.accessoryView = scroll
        approval = perform
        NSApp.activate(ignoringOtherApps:true); panel.deminiaturize(nil); panel.makeKeyAndOrderFront(nil)
        sheet = alert.window
        alert.beginSheetModal(for:panel) { response in
            guard self.active,self.generation == token else { return }
            self.sheet = nil; self.approval?(response == .alertSecondButtonReturn)
        }
    }
    private func dispatch(_ proposal:MacProposal,_ element:MacElement,_ previous:MacObservation,_ app:NSRunningApplication,_ token:Int) {
        guard active,generation == token else { return }
        // Re-scan the exact app/window, never replay against stale or changed controls.
        guard let fresh = try? macObserve(app),CFEqual(previous.window,fresh.window),previous.title == fresh.title,
              let target = fresh.elements.first(where:{element.matches($0)}) else {
            end("The selected app or control changed. Action not performed. Repeat your instruction.",false); return
        }
        // No global keyboard, mouse, clipboard, AppleScript, terminal or process execution.
        let status:AXError
        switch proposal.action {
        case "press": status = AXUIElementPerformAction(target.ref,"AXPress" as CFString)
        case "set_text": status = AXUIElementSetAttributeValue(target.ref,"AXValue" as CFString,proposal.text as CFString)
        case "scroll_up": status = AXUIElementPerformAction(target.ref,"AXDecrement" as CFString)
        case "scroll_down": status = AXUIElementPerformAction(target.ref,"AXIncrement" as CFString)
        default: end("Unsupported action.",false); return
        }
        ticks += 1
        guard status == .success else { end("Mac rejected the action (\(status.rawValue)). It will not be retried automatically.",false); return }
        if proposal.action == "set_text" {
            guard let actual = ax(target.ref,"AXValue") as? String,actual == proposal.text else { end("Text action returned successfully, but the resulting text could not be verified. Check the app.",false); return }
        }
        history.append(clip("\(proposal.action) · \(target.label.isEmpty ? target.role : target.label) · \(proposal.action == "set_text" ? "value verified" : "accepted by macOS; inspect resulting state")",350))
        _ = app.activate(options:[])
        if directAction {
            end(proposal.action == "set_text" ? "Entered and verified the text in the app." : "The selected control accepted the press. Check the app for the resulting state.",true)
            return
        }
        DispatchQueue.main.asyncAfter(deadline:.now()+0.35) { self.next(token) }
    }
}

func macCoreTests() {
    let app = InstalledMacApp(name:"TextEdit",url:URL(fileURLWithPath:"/Applications/TextEdit.app"),identifier:"com.apple.TextEdit",aliases:[])
    let chrome = InstalledMacApp(name:"Google Chrome",url:URL(fileURLWithPath:"/Applications/Google Chrome.app"),identifier:"com.google.Chrome",aliases:["Chrome"])
    precondition(macLaunch("open TextEdit and write a note",apps:[app,chrome])?.task == "write a note")
    precondition(macLaunch("Open Chrome.",apps:[app,chrome])?.app.identifier == chrome.identifier)
    precondition(macLaunch("open Chrome page",apps:[app,chrome]) == nil)
    precondition(macLaunch("open Chromeand write",apps:[app,chrome]) == nil)
    precondition(macLaunch("open /bin/bash",apps:[app,chrome]) == nil)
    let ambiguous = InstalledMacApp(name:"TextEdit",url:URL(fileURLWithPath:"/Other/TextEdit.app"),identifier:"another",aliases:[])
    precondition(macLaunch("open TextEdit",apps:[app,ambiguous]) == nil)
    precondition(macRestrictedApp("com.apple.Terminal") && macSensitive("Enter your password"))
    precondition(MacProposal(["action":"shell","text":"ls"]) == nil)
    precondition(MacProposal(["action":"press","element":100]) == nil)
    let type = MacProposal(["action":"set_text","element":1,"text":"test"])!
    precondition(macAutomatic(bundle:app.identifier,role:"AXTextArea",label:"",current:"",proposal:type))
    precondition(!macAutomatic(bundle:app.identifier,role:"AXTextArea",label:"",current:"existing",proposal:type))
    precondition(!macAutomatic(bundle:"com.apple.mail",role:"AXTextArea",label:"",current:"",proposal:type))
    print("Native Mac routing, proposal validation and approval policy passed")
}

func macLaunchTest() -> Never {
    guard let launch = macLaunch("open Calculator",apps:installedMacApps()) else { print("Calculator app not found"); exit(1) }
    let existing = NSRunningApplication.runningApplications(withBundleIdentifier:launch.app.identifier)
    let configuration = NSWorkspace.OpenConfiguration(); configuration.activates = false
    var done = false, ok = false
    NSWorkspace.shared.openApplication(at:launch.app.url,configuration:configuration) { app,error in
        DispatchQueue.main.async {
            ok = error == nil && app?.isTerminated == false && app?.bundleIdentifier == launch.app.identifier
            if let app = app,!existing.contains(where:{$0.processIdentifier == app.processIdentifier}) { _ = app.terminate() }
            done = true
        }
    }
    let deadline = Date().addingTimeInterval(15)
    while !done && Date() < deadline { _ = RunLoop.main.run(mode:.default,before:Date().addingTimeInterval(0.05)) }
    if ok { print("Verified real Calculator app launch through NSWorkspace") }
    exit(ok ? 0 : 1)
}
