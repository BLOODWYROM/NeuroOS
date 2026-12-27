import AppKit
import ApplicationServices
import Carbon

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

private let macOpenPattern = #"^\s*(?:(?:please|can you|could you|would you|just)\s+)?(?:open(?: up)?|launch|start|switch to|bring up)\s+"#
func macOpening(_ goal:String)->Bool { goal.range(of:macOpenPattern,options:[.regularExpression,.caseInsensitive]) != nil }
// Never interpret model output, a shell command, or a URL as an application path.
func macLaunch(_ goal: String, apps: [InstalledMacApp]) -> MacLaunch? {
    guard let prefix = goal.range(of:macOpenPattern,options:[.regularExpression,.caseInsensitive]) else { return nil }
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

// Spotlight supplements a fresh bounded filesystem scan on each launch request.
final class MacAppCatalog:NSObject {
    static let shared = MacAppCatalog()
    private let query = NSMetadataQuery()
    private(set) var urls:[URL] = []
    func start() {
        guard !query.isStarted else { return }
        query.searchScopes = [NSMetadataQueryLocalComputerScope]
        query.predicate = NSPredicate(format:"kMDItemContentType == %@", "com.apple.application-bundle")
        NotificationCenter.default.addObserver(self,selector:#selector(refresh(_:)),name:.NSMetadataQueryDidFinishGathering,object:query)
        NotificationCenter.default.addObserver(self,selector:#selector(refresh(_:)),name:.NSMetadataQueryDidUpdate,object:query)
        query.start()
    }
    @objc private func refresh(_ notification:Notification) {
        query.disableUpdates(); defer { query.enableUpdates() }
        urls = (0..<min(query.resultCount,1500)).compactMap {
            guard let item = query.result(at:$0) as? NSMetadataItem,
                  let path = item.value(forAttribute:"kMDItemPath") as? String else { return nil }
            return URL(fileURLWithPath:path)
        }
    }
}

func installedMacApps(testRoots:[URL]? = nil) -> [InstalledMacApp] {
    let fm = FileManager.default
    let home = fm.homeDirectoryForCurrentUser
    let roots = ["/Applications","/Applications/Utilities","/System/Applications","/System/Applications/Utilities",
                 home.appendingPathComponent("Applications").path,home.appendingPathComponent("Desktop").path]
    func children(_ url:URL) -> [URL] {
        (try? fm.contentsOfDirectory(at:url,includingPropertiesForKeys:[.isDirectoryKey,.isSymbolicLinkKey,.isAliasFileKey],options:[.skipsHiddenFiles])) ?? []
    }
    var urls:[URL] = []
    var folders = (testRoots ?? roots.map {URL(fileURLWithPath:$0)}).map {($0,0)}
    var scanned = 0
    while !folders.isEmpty && scanned < 3000 {
        let (folder,depth) = folders.removeFirst()
        for item in children(folder).prefix(500) {
            scanned += 1
            let info = try? item.resourceValues(forKeys:[.isDirectoryKey,.isSymbolicLinkKey,.isAliasFileKey])
            if item.pathExtension.lowercased() == "app" || info?.isAliasFile == true || info?.isSymbolicLink == true {
                urls.append(item)
            } else if depth < 2,info?.isDirectory == true,item.pathExtension.isEmpty { folders.append((item,depth+1)) }
        }
    }
    if testRoots == nil {
        urls += MacAppCatalog.shared.urls
        urls += NSWorkspace.shared.runningApplications.filter {$0.activationPolicy == .regular}.compactMap {$0.bundleURL}
        if let finder = NSWorkspace.shared.urlForApplication(withBundleIdentifier:"com.apple.finder") { urls.append(finder) }
    }
    var found:[String:InstalledMacApp] = [:]
    for item in urls {
        let alias = (try? item.resourceValues(forKeys:[.isAliasFileKey]).isAliasFile) == true
        let resolved = alias ? (try? URL(resolvingAliasFileAt:item,options:[.withoutUI,.withoutMounting])) : item.resolvingSymlinksInPath()
        guard let url = resolved,url.pathExtension.lowercased() == "app",
              !url.path.lowercased().contains(".app/contents/"),
              let bundle = Bundle(url:url),let id = bundle.bundleIdentifier,id != "com.neuroos.floki.wake",
              let executable = bundle.executableURL,fm.isExecutableFile(atPath:executable.path) else { continue }
        let key = url.standardizedFileURL.path
        let filename = url.deletingPathExtension().lastPathComponent
        let name = (bundle.object(forInfoDictionaryKey:"CFBundleDisplayName") as? String) ?? filename
        let shortcuts = ["com.google.Chrome":["Chrome"],"com.microsoft.edgemac":["Edge"],
                         "com.microsoft.VSCode":["VS Code","Visual Studio Code"],"com.apple.systempreferences":["System Settings","System Preferences"],
                         "net.whatsapp.WhatsApp":["WhatsApp","Whats App","What's App"]]
        let speechAliases = filename.lowercased() == "whatsapp" ? ["Whats App","What's App"] : []
        let aliases = Array(Set([filename,item.deletingPathExtension().lastPathComponent] + speechAliases + (shortcuts[id] ?? []) + (found[key]?.aliases ?? [])))
        found[key] = InstalledMacApp(name:name,url:url,identifier:id,aliases:aliases)
    }
    return Array(found.values)
}

struct MacStage {
    let launch:MacLaunch?
    let task:String
}
// Explicit user-named switches only. Never execute an app path supplied by a model.
func macStages(_ goal:String,apps:[InstalledMacApp],hasTarget:Bool) -> [MacStage]? {
    let pattern = #"(?i)\s+(?:and then|then|and)\s+(?=(?:open|launch|start|switch to|bring up)\s+)"#
    guard let regex = try? NSRegularExpression(pattern:pattern) else { return nil }
    let ns = goal as NSString
    var parts:[String] = [],start = 0
    for m in regex.matches(in:goal,range:NSRange(location:0,length:ns.length)) {
        parts.append(ns.substring(with:NSRange(location:start,length:m.range.location-start)))
        start = m.range.location+m.range.length
    }
    parts.append(ns.substring(from:start))
    guard parts.count <= 4 else { return nil }
    var stages:[MacStage] = []
    for (index,part) in parts.enumerated() {
        if let launch = macLaunch(part,apps:apps) { stages.append(MacStage(launch:launch,task:launch.task)) }
        else if index == 0,hasTarget,!macOpening(part) {
            stages.append(MacStage(launch:nil,task:part))
        } else { return nil }
    }
    return stages
}

struct MacCommunication {
    let recipient:String
    let message:String?
}
func macCommunication(_ goal:String) -> MacCommunication? {
    let patterns=[#"(?i)^\s*(?:please\s+)?(?:send\s+(?:a\s+)?(?:text|message)\s+to|text|message)\s+(.+?)(?:\s+(?:saying|that says|with the message)\s+|:\s*)(.+)$"#,
                  #"(?i)^\s*(?:please\s+)?(?:(?:voice|audio|video)\s+)?call\s+(.+)$"#]
    for (index,pattern) in patterns.enumerated() {
        guard let regex=try? NSRegularExpression(pattern:pattern),
              let match=regex.firstMatch(in:goal,range:NSRange(goal.startIndex...,in:goal)),
              let recipient=Range(match.range(at:1),in:goal) else { continue }
        let body=index == 0 ? Range(match.range(at:2),in:goal).map {String(goal[$0])} : nil
        return MacCommunication(recipient:String(goal[recipient]).trimmingCharacters(in:.whitespacesAndNewlines),message:body)
    }
    return nil
}
func macOutgoingLabel(_ label:String) -> Bool {
    label.range(of:#"(?i)^\s*(?:send(?: message| text| email)?|voice call|video call|audio call|call|dial|place call|send now)\s*[.!]?$"#,options:.regularExpression) != nil
}
func macEvidenceContains(_ evidence:String,_ expected:String) -> Bool {
    func words(_ s:String)->String { s.lowercased().components(separatedBy:CharacterSet.alphanumerics.inverted).filter{!$0.isEmpty}.joined(separator:" ") }
    let needle=words(expected)
    return !needle.isEmpty && (" "+words(evidence)+" ").contains(" "+needle+" ")
}

private let sensitive = #"(?i)\b(passwords?|passcodes?|passphrases?|credentials?|private keys?|recovery (?:keys?|phrases?|codes?)|one.time (?:codes?|passwords?)|verification codes?|security codes?|otp|credit cards?|cvv|keychain|payment|checkout|purchase|unlock|authentication|touch id|sign in|log in|remote control|developer console|shell prompt)\b"#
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
    let visualID:Int?
    let point:CGPoint?
    let destination:CGPoint?
    let key:String
    let direction:String
    var physical:Bool { ["click_ocr","click_point","double_click","drag","scroll_view","key","type_text"].contains(action) }
    init?(_ value:JSON) {
        guard let action = value["action"] as? String else { return nil }
        self.action = action
        text = value["text"] as? String ?? ""
        element = value["element"] as? Int
        visualID = value["visual_id"] as? Int
        key = value["key"] as? String ?? ""
        direction = value["direction"] as? String ?? ""
        func coordinates(_ x:String,_ y:String) -> CGPoint? {
            guard let px = value[x] as? Int,let py = value[y] as? Int,(1...999).contains(px),(1...999).contains(py) else { return nil }
            return CGPoint(x:CGFloat(px),y:CGFloat(py))
        }
        point = coordinates("x","y")
        destination = coordinates("to_x","to_y")
        let keys = Set(value.keys)
        switch action {
        case "finish","blocked":
            guard keys == ["action","text"], !text.isEmpty, text.count <= 3000 else { return nil }
        case "press","scroll_up","scroll_down":
            guard keys == ["action","element"], let id = element,(1...64).contains(id) else { return nil }
        case "set_text":
            guard keys == ["action","element","text"], let id = element,(1...64).contains(id),
                  value["text"] is String, text.count <= 4000, !text.contains("\0") else { return nil }
        case "click_ocr":
            guard keys == ["action","visual_id"],let id=visualID,(1...64).contains(id) else { return nil }
        case "click_point","double_click":
            guard keys == ["action","x","y"],point != nil else { return nil }
        case "drag":
            guard keys == ["action","x","y","to_x","to_y"],point != nil,destination != nil else { return nil }
        case "key":
            guard keys == ["action","key"],macKeys[key] != nil else { return nil }
        case "scroll_view":
            guard keys == ["action","direction"],["up","down"].contains(direction) else { return nil }
        case "type_text":
            guard keys == ["action","text"],!text.isEmpty,text.unicodeScalars.count <= 1000,
                  !text.unicodeScalars.contains(where:{$0.value < 32 || $0.value == 127}) else { return nil }
        default: return nil
        }
    }
    func points(in frame:MacFrame) -> [CGPoint] {
        if action == "click_ocr",let id=visualID,frame.ocr.indices.contains(id-1) { return [frame.ocr[id-1].point] }
        if action == "scroll_view" { return [CGPoint(x:500,y:500)] }
        if let point=point { return [point] + (destination.map {[$0]} ?? []) }
        return []
    }
    func description(in frame:MacFrame?) -> String {
        if action == "click_ocr",let id=visualID,let frame=frame,frame.ocr.indices.contains(id-1) { return "Click visible label: "+frame.ocr[id-1].text }
        if ["key","scroll_view","type_text"].contains(action) {
            return action == "key" ? "Press "+key : action == "scroll_view" ? "Scroll "+direction : "Type literal text:\n"+text
        }
        if let point=point { return "\(action) at \(Int(point.x)), \(Int(point.y))"+(destination.map {" to \(Int($0.x)), \(Int($0.y))"} ?? "")+" (normalized window coordinates)" }
        return action
    }
}

// Automatically execute only a narrow set of predictable, reversible actions.
// All other supported mutations require exact, user-present approval.
func macAutomatic(bundle:String,role:String,label:String,current:String,proposal:MacProposal) -> Bool {
    if bundle == "com.apple.calculator", role == "AXButton", proposal.action == "press" {
        return ["0","1","2","3","4","5","6","7","8","9","+","−","-","×","÷","=",".","±","%","AC","C",
                "Add","Subtract","Multiply","Divide","Equals","Decimal Point","All Clear","Clear"].contains(label)
    }
    if proposal.action == "press",role == "AXMenuBarItem",["File","Edit","View","Window","Help"].contains(label) { return true }
    if proposal.action == "press",["AXTab","AXButton"].contains(role),["Chats","Contacts","Search","Show Sidebar","Hide Sidebar"].contains(label) { return true }
    if proposal.action == "set_text",["AXTextField","AXComboBox"].contains(role),["Search","Search chats","Search contacts","Search or start new chat"].contains(label),current.isEmpty { return true }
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
    let window:AXUIElement?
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
    if IsSecureEventInputEnabled() { throw MacFailure.message("Secure keyboard input is active. Mac control paused.") }
    if let focus = axElement(root,"AXFocusedUIElement") {
        if axString(focus,"AXRole").contains("Secure") || axString(focus,"AXSubrole").contains("Secure") ||
            macSensitive(axString(focus,"AXTitle")+" "+axString(focus,"AXDescription")) {
            throw MacFailure.message("Sensitive focused input excluded from Mac control.")
        }
    }
    guard let window = axElement(root,"AXFocusedWindow") ?? axElement(root,"AXMainWindow") else {
        return MacObservation(window:nil,title:"",elements:[])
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
                   ["AXButton","AXMenuBarItem","AXMenuItem","AXCheckBox","AXRadioButton","AXPopUpButton","AXTab","AXLink","AXDisclosureTriangle","AXRow","AXCell"].contains(role) { actions.append("press") }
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

private func sameWindow(_ a:MacObservation,_ b:MacObservation) -> Bool {
    guard a.title == b.title else { return false }
    if let x=a.window,let y=b.window { return CFEqual(x,y) }
    return a.window == nil && b.window == nil
}
private func sameContent(_ a:MacObservation,_ b:MacObservation) -> Bool {
    sameWindow(a,b) && a.elements.count == b.elements.count &&
        zip(a.elements,b.elements).allSatisfy { $0.0.matches($0.1) }
}

func macVoiceDecision(_ words:String,challenge:String?) -> Bool? {
    let normalized = words.lowercased().components(separatedBy:CharacterSet.alphanumerics.inverted).filter{!$0.isEmpty}.joined(separator:" ")
    if ["stop","cancel","decline","cancel action","stop floki"].contains(normalized) { return false }
    guard let challenge=challenge,normalized == "approve "+challenge else { return nil }
    return true
}

private func macChallenge() -> String {
    let options = ["amber","apple","bamboo","canyon","cedar","cloud","coral","daisy","delta","eagle","forest","garden","harbor","indigo","jade","lemon",
                   "maple","meadow","moon","ocean","olive","orbit","pearl","pine","river","robin","silver","stone","sunset","tiger","violet","willow"]
    return (0..<3).map{_ in options.randomElement()!}.joined(separator:" ")
}

private final class MacReviewImage:NSView {
    let image:NSImage
    let points:[CGPoint]
    init(frame:NSRect,image:NSImage,points:[CGPoint]) { self.image=image; self.points=points; super.init(frame:frame) }
    required init?(coder:NSCoder) { fatalError("Not supported") }
    override func draw(_ dirtyRect:NSRect) {
        let scale = min(bounds.width/image.size.width,bounds.height/image.size.height)
        let rect = CGRect(x:(bounds.width-image.size.width*scale)/2,y:(bounds.height-image.size.height*scale)/2,
                          width:image.size.width*scale,height:image.size.height*scale)
        image.draw(in:rect)
        for (index,point) in points.enumerated() {
            let p=CGPoint(x:rect.minX+rect.width*point.x/1000,y:rect.maxY-rect.height*point.y/1000)
            let path=NSBezierPath(ovalIn:CGRect(x:p.x-10,y:p.y-10,width:20,height:20))
            NSColor.systemRed.setStroke(); path.lineWidth=3; path.stroke()
            ("\(index+1)" as NSString).draw(at:CGPoint(x:p.x+12,y:p.y),withAttributes:[.font:NSFont.boldSystemFont(ofSize:13),.foregroundColor:NSColor.systemRed])
        }
    }
}

final class MacController {
    private let api = LocalAPI()
    private var generation = 0
    private var planRequest:String?
    private var app:NSRunningApplication?
    private var goal = ""
    private var history:[String] = []
    private var stageResults:[String] = []
    private var stages:[MacStage] = []
    private var stageIndex = 0
    private var approval:((Bool)->Void)?
    private var approvalToken:UUID?
    private(set) var voiceChallenge:String?
    private weak var sheet:NSWindow?
    private weak var panel:NSWindow?
    private var ticks = 0
    private var totalTicks = 0
    private var directAction = false
    private var reviewedOutgoingInput = false
    private var beforeFrame:MacFrame?
    private var beforeAX:MacObservation?
    private var beforeDescription:String?
    private(set) var active = false
    var progress:((String,String)->Void)?
    var completed:((String,Bool)->Void)?
    var reviewVoice:((String)->Void)?
    var voiceApprovalsEnabled = true
    var hasTarget:Bool { app != nil && app?.isTerminated == false }
    func forget() { if !active { app = nil } }
    func cancel(notify:Bool=true) {
        if active { end("Stopped. Changes already made in apps remain.",false,notify:notify) }
    }
    func voiceReview(_ words:String) -> Bool {
        guard active,voiceApprovalsEnabled,let challenge=voiceChallenge,let decision=macVoiceDecision(words,challenge:challenge),
              let sheet=sheet,let parent=sheet.sheetParent,NSApp.isActive,parent.isVisible else { return false }
        parent.endSheet(sheet,returnCode:decision ? .alertSecondButtonReturn : .alertFirstButtonReturn)
        return true
    }
    private func end(_ message:String,_ success:Bool,notify:Bool=true) {
        if let request=planRequest {
            planRequest=nil
            api.json("/api/work/mac-plan/stop",body:["request_id":request]) { _ in }
        }
        generation += 1; active = false; approval = nil; voiceChallenge = nil; approvalToken = nil
        if let sheet = sheet,let parent = sheet.sheetParent { parent.endSheet(sheet,returnCode:.cancel) }
        sheet = nil; beforeFrame=nil; beforeAX=nil; beforeDescription=nil; stages=[]
        let prefix = stageResults.isEmpty ? "" : stageResults.joined(separator:"\n\n")+"\n\n"
        stageResults=[]
        if notify { completed?(prefix+message,success) }
    }
    func start(_ instruction:String,stages newStages:[MacStage],window:NSWindow) {
        guard !active,!newStages.isEmpty,newStages.count <= 4 else { return }
        active=true; generation += 1
        stages=newStages; stageIndex=0; stageResults=[]; totalTicks=0; panel=window
        launchStage(generation)
    }
    private func launchStage(_ token:Int) {
        guard active,generation == token,stages.indices.contains(stageIndex) else { return }
        let stage=stages[stageIndex]
        goal=stage.task; history=[]; ticks=0; directAction=false; reviewedOutgoingInput=false
        if goal.range(of:#"(?i)^\s*(?:please\s+)?send\s+(?:a\s+)?(?:text|message)\s+to\s+"#,options:.regularExpression) != nil,macCommunication(goal) == nil {
            end("Tell me the exact message, for example: send a text to Alex saying I will be there at five.",false); return
        }
        beforeFrame=nil; beforeAX=nil; beforeDescription=nil
        if let launch=stage.launch {
            app=nil
            progress?("Opening \(launch.app.name)…","Stage \(stageIndex+1) of \(stages.count) · launching installed app.")
            let options=NSWorkspace.OpenConfiguration(); options.activates=true
            NSWorkspace.shared.openApplication(at:launch.app.url,configuration:options) { running,error in
                DispatchQueue.main.async {
                    guard self.active,self.generation == token else { return }
                    guard error == nil,let running=running,!running.isTerminated,running.bundleIdentifier == launch.app.identifier,
                          running.bundleURL?.resolvingSymlinksInPath().path == launch.app.url.resolvingSymlinksInPath().path else {
                        self.end("Could not verify that \(launch.app.name) opened.",false); return
                    }
                    self.app=running
                    if self.goal.isEmpty { self.finishStage("Opened \(running.localizedName ?? launch.app.name).",token); return }
                    DispatchQueue.main.asyncAfter(deadline:.now()+0.45) { self.begin(token) }
                }
            }
        } else { begin(token) }
    }
    private func finishStage(_ result:String,_ token:Int) {
        guard active,generation == token else { return }
        if stageIndex+1 < stages.count {
            stageResults.append(result); stageIndex += 1; launchStage(token)
        } else { end(result,true) }
    }
    private func begin(_ token:Int) {
        guard active,generation == token else { return }
        guard let app=app,!app.isTerminated,let bundle=app.bundleIdentifier else { end("Choose an installed Mac app first.",false); return }
        guard !macRestrictedApp(bundle) else { end("Opened the app, but its sensitive controls are outside Floki’s desktop permissions.",false); return }
        if !AXIsProcessTrusted() {
            _ = AXIsProcessTrustedWithOptions(["AXTrustedCheckOptionPrompt":true] as CFDictionary)
            end("Enable Floki Wake in System Settings → Privacy & Security → Accessibility, then repeat the task.",false); return
        }
        if #available(macOS 14.0,*),!CGPreflightScreenCaptureAccess(),!UserDefaults.standard.bool(forKey:"askedMacVisionPermission") {
            UserDefaults.standard.set(true,forKey:"askedMacVisionPermission")
            _ = CGRequestScreenCaptureAccess()
        }
        // Initial user instruction permits activation; subsequent focus changes
        // outside Floki's review stop the workflow rather than hijacking input.
        _ = app.activate(options:[])
        DispatchQueue.main.asyncAfter(deadline:.now()+0.35) { self.next(token) }
    }
    private func next(_ token:Int) {
        guard active,generation == token,let app=app else { return }
        guard ticks < 24,totalTicks < 48 else { end("Reached the action safety limit. Review the apps and give the next instruction.\n"+history.joined(separator:"\n"),false); return }
        guard macFrontmost(app) else { end("The selected app is no longer in front. Repeat your instruction to resume.",false); return }
        DispatchQueue.global(qos:.userInitiated).async {
            let result=Result { try macObserve(app) }
            DispatchQueue.main.async {
                guard self.active,self.generation == token else { return }
                do { self.observed(try result.get(),app,token) }
                catch { self.end(error.localizedDescription,false) }
            }
        }
    }
    private func observed(_ observation:MacObservation,_ app:NSRunningApplication,_ token:Int) {
        guard active,generation == token else { return }
        guard macFrontmost(app) else { end("App focus changed. No input dispatched.",false); return }
        progress?("Inspecting \(app.localizedName ?? "app")…","Stage \(stageIndex+1)/\(stages.count) · "+history.suffix(2).joined(separator:" · "))
        if #available(macOS 14.0,*),CGPreflightScreenCaptureAccess() {
            macCapture(app) { result in
                guard self.active,self.generation == token else { return }
                switch result {
                case .success(let frame): self.plan(observation,frame,app,token)
                case .failure(let error):
                    if let visualError=error as? MacVisualError,case .sensitive=visualError { self.end(error.localizedDescription,false) }
                    else if macFrontmost(app) && !observation.elements.isEmpty { self.plan(observation,nil,app,token) }
                    else { self.end(error.localizedDescription,false) }
                }
            }
        } else { plan(observation,nil,app,token) }
    }
    private func plan(_ observation:MacObservation,_ frame:MacFrame?,_ app:NSRunningApplication,_ token:Int) {
        guard active,generation == token,macFrontmost(app) else { return }
        if let description=beforeDescription {
            let visualChanged:Bool? = beforeFrame.flatMap { old in frame.map {!old.consistent(with:$0,points:[])} }
            let axChanged=beforeAX.map {!sameContent($0,observation)} ?? false
            let changed = visualChanged == true || axChanged
            history.append(clip(description+" · "+(changed ? "new app state observed" : "no verified visible change; do not repeat the same input"),350))
            beforeDescription=nil; beforeFrame=nil; beforeAX=nil
            if directAction {
                if changed { finishStage("Input dispatched to \(app.localizedName ?? "the selected app"); observed a changed app state. Review the result.",token) }
                else { end("Input dispatched to the selected app, but no visible result could be verified. Check the app before retrying.",false) }
                return
            }
        }
        guard frame != nil || !observation.elements.isEmpty else {
            end("No accessible controls. Enable Screen & System Audio Recording for Floki Wake to use visual control on macOS 14 or later.",false); return
        }
        if ticks == 0 {
            if let prefix=goal.range(of:#"^(?:click|press|select)\s+"#,options:[.regularExpression,.caseInsensitive]) {
                let label=String(goal[prefix.upperBound...]).trimmingCharacters(in:.whitespacesAndNewlines)
                let options=observation.elements.enumerated().filter {$0.element.actions.contains("press") && $0.element.label.caseInsensitiveCompare(label) == .orderedSame}
                if options.count == 1,let match=options.first,let p=MacProposal(["action":"press","element":match.offset+1]) {
                    directAction=true; review(p,match.element,observation,frame,app,token); return
                }
                if let frame=frame {
                    let matches=frame.ocr.enumerated().filter {$0.element.text.caseInsensitiveCompare(label) == .orderedSame}
                    if matches.count == 1,let match=matches.first,let p=MacProposal(["action":"click_ocr","visual_id":match.offset+1]) {
                        directAction=true; review(p,nil,observation,frame,app,token); return
                    }
                    if macKeys[label.lowercased()] != nil,let p=MacProposal(["action":"key","key":label.lowercased()]) {
                        directAction=true; review(p,nil,observation,frame,app,token); return
                    }
                }
            }
            if let prefix=goal.range(of:#"^(?:type|enter)\s+"#,options:[.regularExpression,.caseInsensitive]) {
                let text=String(goal[prefix.upperBound...])
                let options=observation.elements.enumerated().filter {$0.element.actions.contains("set_text")}
                if options.count == 1,let match=options.first,let p=MacProposal(["action":"set_text","element":match.offset+1,"text":text]) {
                    directAction=true; review(p,match.element,observation,frame,app,token); return
                } else if frame != nil,let p=MacProposal(["action":"type_text","text":text]) {
                    directAction=true; review(p,nil,observation,frame,app,token); return
                }
            }
            if frame != nil,["scroll up","scroll down"].contains(goal.lowercased()),let p=MacProposal(["action":"scroll_view","direction":goal.lowercased().hasSuffix("up") ? "up" : "down"]) {
                directAction=true; review(p,nil,observation,frame,app,token); return
            }
        }
        var body:JSON=["goal":goal,"app":clip(app.localizedName ?? "Mac app",200),"window":observation.title.isEmpty ? (frame?.title ?? "") : observation.title,
                       "elements":observation.elements.enumerated().map {$0.element.json($0.offset+1)},"history":Array(history.suffix(24))]
        if let frame=frame { body["visual"]=frame.json; body["keyboard"]=macKeyboardAvailable() }
        if let last=stageResults.last { body["previous_stage"]=clip(last,2500) }
        progress?("Planning next Mac action…",history.suffix(2).joined(separator:"\n"))
        let request=newVoiceID(); planRequest=request; body["request_id"]=request
        api.json("/api/work/mac-plan",body:body) { result in
            guard self.active,self.generation == token,self.planRequest == request else { return }
            self.planRequest=nil
            switch result {
            case .failure(let error): self.end("Mac planning stopped. \(error.localizedDescription)\n"+self.history.joined(separator:"\n"),false)
            case .success(let data):
                guard let proposal=MacProposal(data) else { self.end("Invalid Mac action. Nothing dispatched.",false); return }
                if proposal.action == "finish" || proposal.action == "blocked" {
                    let report=(proposal.action == "finish" ? "App observation (model report; review the result):\n" : "Task stopped:\n")+proposal.text +
                        (self.history.isEmpty ? "" : "\n\nAction receipts:\n"+self.history.joined(separator:"\n"))
                    if proposal.action == "finish" {
                        if macCommunication(self.goal) != nil {
                            guard self.reviewedOutgoingInput else {
                                self.end("Communication not verified: there is no reviewed outgoing-action receipt. Check the app before trying again.",false); return
                            }
                            self.finishStage("Outgoing input was reviewed and dispatched. Delivery or call connection is not independently verified.\n"+report,token)
                        } else { self.finishStage(report,token) }
                    } else { self.end(report,false) }; return
                }
                if proposal.physical {
                    guard let frame=frame,proposal.action != "click_ocr" || !proposal.points(in:frame).isEmpty else { self.end("No current visual target. Nothing dispatched.",false); return }
                    self.review(proposal,nil,observation,frame,app,token); return
                }
                guard let id=proposal.element,observation.elements.indices.contains(id-1) else { self.end("Invalid control. Nothing dispatched.",false); return }
                let element=observation.elements[id-1]
                guard element.actions.contains(proposal.action) else { self.end("Control does not support the proposed action.",false); return }
                self.review(proposal,element,observation,frame,app,token)
            }
        }
    }
    private func review(_ proposal:MacProposal,_ element:MacElement?,_ observation:MacObservation,_ frame:MacFrame?,_ app:NSRunningApplication,_ token:Int) {
        guard active,generation == token,macFrontmost(app) else { end("App focus changed. No input dispatched.",false); return }
        let label = element?.label ?? (proposal.visualID.flatMap { id in frame.flatMap { $0.ocr.indices.contains(id-1) ? $0.ocr[id-1].text : nil } } ?? "")
        let target = element.map {"\($0.role) · \($0.label)"} ?? proposal.description(in:frame)
        if macOutgoingLabel(label) {
            guard let requested=macCommunication(goal) else {
                end("Specify the recipient and exact message or call explicitly before approving a communication action.",false); return
            }
            let evidence=([observation.title,frame?.title ?? ""]+observation.elements.flatMap {[$0.label,$0.value]}+(frame?.ocr.map {$0.text} ?? [])).joined(separator:" ")
            guard macEvidenceContains(evidence,requested.recipient),
                  requested.message.map({macEvidenceContains(evidence,$0)}) ?? true else {
                end("I could not verify the requested recipient or message in the current app window. Check the draft and recipient before sending or calling.",false); return
            }
        }
        let exact = (proposal.action == "set_text" ? "Replace field: " : proposal.action+" · ")+target+(proposal.action == "set_text" ? "\nNew text:\n"+proposal.text : "")
        let textIntent=goal.range(of:#"\b(write|type|enter|draft|create|insert|compose|find|search)\b"#,options:[.regularExpression,.caseInsensitive]) != nil
        if let element=element,(proposal.action != "set_text" || textIntent),
           macAutomatic(bundle:app.bundleIdentifier ?? "",role:element.role,label:element.label,current:element.value,proposal:proposal) {
            dispatch(proposal,element,observation,frame,app,token,reviewed:false); return
        }
        guard let panel=panel else { end("Review window unavailable.",false); return }
        let challenge=voiceApprovalsEnabled ? macChallenge() : nil
        let reviewID=UUID(); approvalToken=reviewID; voiceChallenge=challenge
        progress?("Mac action requires approval",challenge.map {"Say “Floki approve \($0)” or cancel."} ?? "Review the exact target and action.")
        let alert=NSAlert()
        alert.messageText="Approve this Mac action?"
        alert.informativeText="\(app.localizedName ?? "App") · \(observation.title.isEmpty ? frame?.title ?? "" : observation.title)\n"+(challenge.map {"Say “Floki approve \($0)” only if the actual target and action are correct."} ?? "Check the displayed target and action.")
        alert.addButton(withTitle:"Cancel"); alert.addButton(withTitle:"Approve")
        let detail=NSTextView(frame:NSRect(x:0,y:0,width:418,height:156))
        detail.isEditable=false; detail.font = .monospacedSystemFont(ofSize:11,weight:.regular)
        let evidence=observation.elements.filter {!$0.label.isEmpty || !$0.value.isEmpty}.prefix(50).map {"\($0.label) \(clip($0.value,120))"}.joined(separator:"\n")
        detail.string="YOUR VOICE REQUEST:\n\(goal)\n\nPROPOSED ACTION:\n\(exact)\n\nVISIBLE APP CONTEXT (untrusted):\n"+evidence
        let scroll=NSScrollView(frame:detail.frame); scroll.documentView=detail; scroll.hasVerticalScroller=true
        let stack=NSStackView(); stack.orientation = .vertical; stack.alignment = .centerX
        stack.addArrangedSubview(scroll); scroll.widthAnchor.constraint(equalToConstant:418).isActive=true; scroll.heightAnchor.constraint(equalToConstant:156).isActive=true
        if let frame=frame,let image=NSImage(data:frame.jpeg) {
            let preview=MacReviewImage(frame:NSRect(x:0,y:0,width:418,height:220),image:image,points:proposal.points(in:frame))
            stack.addArrangedSubview(preview); preview.widthAnchor.constraint(equalToConstant:418).isActive=true; preview.heightAnchor.constraint(equalToConstant:220).isActive=true
        }
        stack.frame=NSRect(x:0,y:0,width:424,height:frame == nil ? 162 : 390)
        alert.accessoryView=stack
        approval={allowed in
            guard self.active,self.generation == token,self.approvalToken == reviewID else { return }
            self.approval=nil; self.approvalToken=nil; self.voiceChallenge=nil
            if allowed {
                _ = app.activate(options:[])
                DispatchQueue.main.asyncAfter(deadline:.now()+0.35) {
                    self.dispatch(proposal,element,observation,frame,app,token,reviewed:true)
                }
            } else { self.end("Action declined or expired. No additional changes made.",false) }
        }
        NSApp.activate(ignoringOtherApps:true); panel.deminiaturize(nil); panel.makeKeyAndOrderFront(nil)
        sheet=alert.window
        alert.beginSheetModal(for:panel) { response in
            guard self.active,self.generation == token,self.approvalToken == reviewID else { return }
            self.sheet=nil; self.approval?(response == .alertSecondButtonReturn)
        }
        // Review speech is generated from the user's goal and the fixed action
        // summary; mic listening is paused during speech by Wake.
        if let challenge=challenge {
            reviewVoice?("Review the action in \(app.localizedName ?? "the app"). Your request: "+clip(goal,180)+". Proposed action: "+clip(exact,140)+". Say Floki approve \(challenge), or Floki cancel.")
        }
        DispatchQueue.main.asyncAfter(deadline:.now()+90) {
            guard self.active,self.approvalToken == reviewID,let sheet=self.sheet,let parent=sheet.sheetParent else { return }
            parent.endSheet(sheet,returnCode:.cancel)
        }
    }
    private func dispatch(_ proposal:MacProposal,_ element:MacElement?,_ previous:MacObservation,_ frame:MacFrame?,_ app:NSRunningApplication,_ token:Int,reviewed:Bool) {
        guard active,generation == token else { return }
        guard macFrontmost(app) else { end("App or window changed. Action not performed.",false); return }
        DispatchQueue.global(qos:.userInitiated).async {
            let fresh=try? macObserve(app)
            DispatchQueue.main.async {
                guard self.active,self.generation == token else { return }
                guard let fresh=fresh,macFrontmost(app),sameWindow(previous,fresh) else {
                    self.end("App or window changed. Action not performed.",false); return
                }
                self.dispatchFresh(proposal,element,previous,frame,app,token,reviewed:reviewed,fresh:fresh)
            }
        }
    }
    private func dispatchFresh(_ proposal:MacProposal,_ element:MacElement?,_ previous:MacObservation,_ frame:MacFrame?,_ app:NSRunningApplication,_ token:Int,reviewed:Bool,fresh:MacObservation) {
        guard active,generation == token else { return }
        let target=element.flatMap { expected in fresh.elements.first(where:{expected.matches($0)}) }
        guard proposal.physical || target != nil else { end("Selected control changed. Action not performed.",false); return }
        // An outgoing message/call or any reviewed action must remain bound
        // to the observed context, not merely a generic Send/Call button.
        if reviewed && !sameContent(previous,fresh) { end("The app context changed during review. Repeat the instruction.",false); return }
        let record:(MacFrame?)->Void = { current in
            guard self.active,self.generation == token else { return }
            self.ticks += 1; self.totalTicks += 1
            if reviewed,let communication=macCommunication(self.goal) {
                let recognized=target.map {macOutgoingLabel($0.label)} ?? false
                let physicalTrigger=["click_ocr","click_point","double_click"].contains(proposal.action) || (proposal.action == "key" && proposal.key == "return")
                let evidence=([fresh.title,current?.title ?? ""]+fresh.elements.flatMap {[$0.label,$0.value]}+(current?.ocr.map {$0.text} ?? [])).joined(separator:" ")
                if (recognized || physicalTrigger),macEvidenceContains(evidence,communication.recipient),
                   communication.message.map({macEvidenceContains(evidence,$0)}) ?? true {
                    self.reviewedOutgoingInput=true
                }
            }
            if self.directAction && proposal.action == "set_text" { self.finishStage("Entered and verified the text in \(app.localizedName ?? "the app").",token); return }
            self.beforeAX=fresh; self.beforeFrame=current
            self.beforeDescription=clip("\(proposal.action) · \(target?.label ?? proposal.description(in:current))",180)
            DispatchQueue.main.asyncAfter(deadline:.now()+0.45) { self.next(token) }
        }
        let perform:(MacFrame?)->Void = { current in
            guard self.active,self.generation == token else { return }
            guard macFrontmost(app),macKeyboardAvailable() else { self.end("Mac focus or secure input changed. Nothing dispatched.",false); return }
            if proposal.physical {
                do {
                    guard let current=current else { throw MacVisualError.changed }
                    try macDispatchVisual(proposal,frame:current,app:app,
                        canContinue:{self.active && self.generation == token}) { ok in
                        guard self.active,self.generation == token else { return }
                        guard ok else { self.end("Input interrupted or focus changed. Review any partial input.",false); return }
                        record(current)
                    }
                } catch { self.end(error.localizedDescription,false) }
                return
            } else {
                guard let target=target else { self.end("Control not found.",false); return }
                let status:AXError
                switch proposal.action {
                case "press": status=AXUIElementPerformAction(target.ref,"AXPress" as CFString)
                case "set_text": status=AXUIElementSetAttributeValue(target.ref,"AXValue" as CFString,proposal.text as CFString)
                case "scroll_up": status=AXUIElementPerformAction(target.ref,"AXDecrement" as CFString)
                case "scroll_down": status=AXUIElementPerformAction(target.ref,"AXIncrement" as CFString)
                default: self.end("Unsupported action.",false); return
                }
                guard status == .success else { self.end("Mac rejected the action (\(status.rawValue)). It will not be retried automatically.",false); return }
                if proposal.action == "set_text" {
                    guard let actual=ax(target.ref,"AXValue") as? String,actual == proposal.text else { self.end("Text replacement could not be verified. Check the app.",false); return }
                }
            }
            record(current)
        }
        if let frame=frame,reviewed || proposal.physical {
            macCapture(app) { result in
                guard self.active,self.generation == token else { return }
                guard case .success(let current)=result,frame.consistent(with:current,points:proposal.points(in:frame)) else {
                    self.end("The reviewed screenshot or visual target changed. Input not dispatched.",false); return
                }
                perform(current)
            }
        } else { perform(frame) }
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
    do {
        let fm=FileManager.default,root=fm.temporaryDirectory.appendingPathComponent("floki-catalog-"+UUID().uuidString)
        try fm.createDirectory(at:root,withIntermediateDirectories:true)
        defer { try? fm.removeItem(at:root) }
        precondition(installedMacApps(testRoots:[root]).isEmpty)
        let bundle=root.appendingPathComponent("New App.app"),macos=bundle.appendingPathComponent("Contents/MacOS")
        try fm.createDirectory(at:macos,withIntermediateDirectories:true)
        let binary=macos.appendingPathComponent("TestApp")
        try Data("#!/bin/sh\nexit 0\n".utf8).write(to:binary)
        try fm.setAttributes([.posixPermissions:0o700],ofItemAtPath:binary.path)
        let info:[String:Any]=["CFBundleName":"New App","CFBundleDisplayName":"New App","CFBundleIdentifier":"com.floki.fixture","CFBundleExecutable":"TestApp","CFBundlePackageType":"APPL"]
        try PropertyListSerialization.data(fromPropertyList:info,format:.xml,options:0).write(to:bundle.appendingPathComponent("Contents/Info.plist"))
        try fm.createSymbolicLink(at:root.appendingPathComponent("Desktop Alias.app"),withDestinationURL:bundle)
        let listed=installedMacApps(testRoots:[root])
        precondition(macLaunch("open New App",apps:listed)?.app.identifier == "com.floki.fixture")
        precondition(macLaunch("open Desktop Alias",apps:listed)?.app.identifier == "com.floki.fixture")
    } catch { fatalError("Dynamic app catalog test failed: \(error)") }
    precondition(macStages("open TextEdit and write a note then open Chrome",apps:[app,chrome],hasTarget:false)?.count == 2)
    precondition(macStages("open Chrome then open MissingApp",apps:[app,chrome],hasTarget:false) == nil)
    precondition(macStages("type hello then open Chrome",apps:[app,chrome],hasTarget:true)?.count == 2)
    precondition(macVoiceDecision("Approve amber cedar river.",challenge:"amber cedar river") == true)
    precondition(macVoiceDecision("approve amber cedar river later",challenge:"amber cedar river") == nil)
    precondition(macVoiceDecision("yes",challenge:"amber cedar river") == nil)
    precondition(macVoiceDecision("cancel",challenge:nil) == false)
    precondition(macCommunication("send a text to Alex saying I'll be there")?.recipient == "Alex")
    precondition(macCommunication("video call Alex")?.message == nil && macCommunication("video call Alex")?.recipient == "Alex")
    precondition(macEvidenceContains("Chat with Alex • I'll be there","Alex") && !macEvidenceContains("Chat with Alexander","Alex"))
    precondition(MacProposal(["action":"click_point","x":1000,"y":50]) == nil)
    precondition(MacProposal(["action":"key","key":"cmd+q"]) == nil)
    precondition(MacProposal(["action":"type_text","text":"hello\n"]) == nil)
    print("Native Mac routing, cross-app stages, voice approvals, communication evidence and control policy passed")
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
