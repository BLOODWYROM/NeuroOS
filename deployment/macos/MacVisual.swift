import AppKit
import ApplicationServices
import ScreenCaptureKit
import Vision
import Carbon

enum MacVisualError:LocalizedError {
    case unavailable(String), sensitive, changed, input
    var errorDescription:String? {
        switch self {
        case .unavailable(let message): return message
        case .sensitive: return "Sensitive or secure window excluded from visual control."
        case .changed: return "The window or its contents changed. No further input was dispatched."
        case .input: return "macOS input could not be safely dispatched."
        }
    }
}

struct MacOCR {
    let text:String
    let x:Int
    let y:Int
    var point:CGPoint { CGPoint(x:CGFloat(x),y:CGFloat(y)) }
    func json(_ id:Int) -> JSON { ["id":id,"text":text,"x":x,"y":y] }
}

struct MacFrame {
    let windowID:CGWindowID
    let pid:pid_t
    let title:String
    let bounds:CGRect
    let width:Int
    let height:Int
    let jpeg:Data
    let ocr:[MacOCR]
    let sample:[UInt8]
    var json:JSON {
        ["width":width,"height":height,"image":jpeg.base64EncodedString(),
         "ocr":ocr.enumerated().map {$0.element.json($0.offset+1)}]
    }
    func desktopPoint(_ p:CGPoint) -> CGPoint? {
        guard p.x >= 1,p.x <= 999,p.y >= 1,p.y <= 999,bounds.width > 0,bounds.height > 0 else { return nil }
        return CGPoint(x:bounds.minX+p.x*bounds.width/1000,y:bounds.minY+p.y*bounds.height/1000)
    }
    // Compare the whole current window as well as the target patches and OCR.
    // Small caret/antialias changes are tolerated, but changed dialogs, text,
    // recipients, target patches, window geometry or identity invalidate review.
    func consistent(with newer:MacFrame,points:[CGPoint]) -> Bool {
        guard windowID == newer.windowID,pid == newer.pid,title == newer.title,bounds == newer.bounds,
              width == newer.width,height == newer.height,sample.count == 4096,newer.sample.count == sample.count,
              ocr.count == newer.ocr.count else { return false }
        for (a,b) in zip(ocr,newer.ocr) {
            guard a.text == b.text,abs(a.x-b.x) <= 6,abs(a.y-b.y) <= 6 else { return false }
        }
        let differences = zip(sample,newer.sample).map {abs(Int($0.0)-Int($0.1))}
        guard differences.reduce(0,+) <= 4096, differences.filter({$0 > 22}).count <= 35 else { return false }
        for p in points {
            let x = Int(p.x*64/1000),y = Int(p.y*64/1000)
            for yy in max(0,y-2)...min(63,y+2) {
                for xx in max(0,x-2)...min(63,x+2) where differences[yy*64+xx] > 12 { return false }
            }
        }
        return true
    }
}

// Only inspect window metadata, not the contents of other applications.
private func onscreenMacWindows() -> [[String:Any]] {
    (CGWindowListCopyWindowInfo([.optionOnScreenOnly,.excludeDesktopElements],kCGNullWindowID) as? [[String:Any]]) ?? []
}
private func windowBounds(_ info:[String:Any]) -> CGRect? {
    guard let dict = info[kCGWindowBounds as String] as? [String:Any] else { return nil }
    return CGRect(dictionaryRepresentation:dict as CFDictionary)
}
private func frontWindow(_ pid:pid_t) -> (CGWindowID,CGRect)? {
    for info in onscreenMacWindows() {
        guard (info[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value == pid,
              (info[kCGWindowLayer as String] as? NSNumber)?.intValue == 0,
              let id = (info[kCGWindowNumber as String] as? NSNumber)?.uint32Value,
              let frame = windowBounds(info), frame.width >= 80,frame.height >= 60 else { continue }
        return (id,frame)
    }
    return nil
}
private func pointOwned(_ point:CGPoint,frame:MacFrame) -> Bool {
    for info in onscreenMacWindows() {
        guard let bounds = windowBounds(info),bounds.contains(point),
              (info[kCGWindowAlpha as String] as? NSNumber)?.doubleValue != 0 else { continue }
        return (info[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value == frame.pid &&
            (info[kCGWindowNumber as String] as? NSNumber)?.uint32Value == frame.windowID
    }
    return false
}
func macFrontmost(_ app:NSRunningApplication) -> Bool {
    !app.isTerminated && NSWorkspace.shared.frontmostApplication?.processIdentifier == app.processIdentifier &&
        app.bundleIdentifier.map {!macRestrictedApp($0)} == true && AXIsProcessTrusted()
}

private func graySample(_ image:CGImage) -> [UInt8]? {
    var bytes = [UInt8](repeating:0,count:4096)
    let success = bytes.withUnsafeMutableBytes { ptr -> Bool in
        guard let ctx = CGContext(data:ptr.baseAddress,width:64,height:64,bitsPerComponent:8,bytesPerRow:64,
                                  space:CGColorSpaceCreateDeviceGray(),bitmapInfo:CGImageAlphaInfo.none.rawValue) else { return false }
        ctx.interpolationQuality = .medium
        // CGContext bitmap rows are top-first for this untransformed draw.
        ctx.draw(image,in:CGRect(x:0,y:0,width:64,height:64))
        return true
    }
    return success ? bytes : nil
}

func macOCR(_ image:CGImage) throws -> [MacOCR] {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .fast
    request.usesLanguageCorrection = false
    try VNImageRequestHandler(cgImage:image,options:[:]).perform([request])
    var result:[MacOCR] = []
    // Scan all recognized content for secure labels before truncation.
    for item in request.results ?? [] {
        guard let text = item.topCandidates(1).first?.string,!text.isEmpty else { continue }
        if macSensitive(text) { throw MacVisualError.sensitive }
        let x = min(999,max(1,Int(item.boundingBox.midX*1000)))
        let y = min(999,max(1,Int((1-item.boundingBox.midY)*1000)))
        if result.count < 64 { result.append(MacOCR(text:String(text.unicodeScalars.prefix(180)),x:x,y:y)) }
    }
    return result.sorted { a,b in a.y == b.y ? a.x < b.x : a.y < b.y }
}

func macCapture(_ app:NSRunningApplication,completion:@escaping (Result<MacFrame,Error>)->Void) {
    var finished=false
    let settle:(Result<MacFrame,Error>)->Void = { result in
        guard !finished else { return }
        finished=true; completion(result)
    }
    DispatchQueue.main.asyncAfter(deadline:.now()+10) { settle(.failure(MacVisualError.unavailable("Window capture timed out."))) }
    macCaptureWindow(app,completion:settle)
}

private func macCaptureWindow(_ app:NSRunningApplication,completion:@escaping (Result<MacFrame,Error>)->Void) {
    guard #available(macOS 14.0,*) else { completion(.failure(MacVisualError.unavailable("Visual Mac control requires macOS 14 or newer."))); return }
    guard CGPreflightScreenCaptureAccess() else { completion(.failure(MacVisualError.unavailable("Grant Floki Wake Screen & System Audio Recording permission for visual actions."))); return }
    guard macFrontmost(app),!IsSecureEventInputEnabled(),let (id,bounds) = frontWindow(app.processIdentifier) else {
        completion(.failure(MacVisualError.unavailable("Bring the selected app to the foreground and open a normal window."))); return
    }
    let pid = app.processIdentifier
    SCShareableContent.getExcludingDesktopWindows(true,onScreenWindowsOnly:true) { content,error in
        guard error == nil,let window = content?.windows.first(where:{$0.windowID == id && $0.owningApplication?.processID == pid}),
              window.frame == bounds else {
            DispatchQueue.main.async { completion(.failure(MacVisualError.changed)) }; return
        }
        let title = window.title ?? ""
        if macSensitive(title) {
            DispatchQueue.main.async { completion(.failure(MacVisualError.sensitive)) }; return
        }
        let filter = SCContentFilter(desktopIndependentWindow:window)
        let config = SCStreamConfiguration()
        let scale = min(1.0,1280/max(bounds.width,bounds.height))
        config.width = max(32,Int(bounds.width*scale))
        config.height = max(32,Int(bounds.height*scale))
        config.showsCursor = false
        config.ignoreShadowsSingleWindow = true
        SCScreenshotManager.captureImage(contentFilter:filter,configuration:config) { image,error in
            guard error == nil,let image = image else {
                DispatchQueue.main.async { completion(.failure(MacVisualError.unavailable("Window screenshot unavailable."))) }; return
            }
            DispatchQueue.global(qos:.userInitiated).async {
                let result:Result<MacFrame,Error>
                do {
                    let ocr = try macOCR(image)
                    guard let sample = graySample(image),
                          let jpeg = NSBitmapImageRep(cgImage:image).representation(using:.jpeg,properties:[.compressionFactor:0.62]),
                          jpeg.count <= 400_000 else { throw MacVisualError.unavailable("Window screenshot exceeds the visual limit.") }
                    result = .success(MacFrame(windowID:id,pid:pid,title:String(title.unicodeScalars.prefix(200)),bounds:bounds,
                                                width:image.width,height:image.height,jpeg:jpeg,ocr:ocr,sample:sample))
                } catch { result = .failure(error) }
                DispatchQueue.main.async {
                    guard macFrontmost(app),let current = frontWindow(pid),current.0 == id,current.1 == bounds else {
                        completion(.failure(MacVisualError.changed)); return
                    }
                    completion(result)
                }
            }
        }
    }
}

let macKeys:[String:(CGKeyCode,CGEventFlags)] = [
    "return":(36,[]),"tab":(48,[]),"escape":(53,[]),"space":(49,[]),"backspace":(51,[]),
    "up":(126,[]),"down":(125,[]),"left":(123,[]),"right":(124,[]),
    "cmd+a":(0,.maskCommand),"cmd+f":(3,.maskCommand),"cmd+n":(45,.maskCommand),
    "cmd+s":(1,.maskCommand),"cmd+z":(6,.maskCommand),"cmd+w":(13,.maskCommand),
    "cmd+l":(37,.maskCommand),"shift+tab":(48,.maskShift)
]

func macKeyboardAvailable() -> Bool { AXIsProcessTrusted() && !IsSecureEventInputEnabled() }

// All events are addressed to the verified selected PID, never HID-wide.
// Foreground, window identity, unobscured target and secure-input checks are
// repeated immediately before dispatch. No global hotkeys or clipboard access.
func macDispatchVisual(_ proposal:MacProposal,frame:MacFrame,app:NSRunningApplication,
                       canContinue:@escaping ()->Bool,completion:@escaping (Bool)->Void) throws {
    guard macFrontmost(app),macKeyboardAvailable(),frame.pid == app.processIdentifier,
          let front = frontWindow(frame.pid),front.0 == frame.windowID,front.1 == frame.bounds else { throw MacVisualError.changed }
    let points = proposal.points(in:frame)
    var desktop:[CGPoint] = []
    for p in points {
        guard let point = frame.desktopPoint(p),pointOwned(point,frame:frame) else { throw MacVisualError.changed }
        desktop.append(point)
    }
    let pid = frame.pid
    let source = CGEventSource(stateID:.privateState)
    func mouse(_ type:CGEventType,_ p:CGPoint,_ count:Int64 = 1) throws -> CGEvent {
        guard let event = CGEvent(mouseEventSource:source,mouseType:type,mouseCursorPosition:p,mouseButton:.left) else { throw MacVisualError.input }
        event.setIntegerValueField(.mouseEventClickState,value:count)
        return event
    }
    var events:[CGEvent] = []
    switch proposal.action {
    case "click_ocr","click_point","double_click":
        guard let p = desktop.first else { throw MacVisualError.input }
        events = [try mouse(.leftMouseDown,p),try mouse(.leftMouseUp,p)]
        if proposal.action == "double_click" { events += [try mouse(.leftMouseDown,p,2),try mouse(.leftMouseUp,p,2)] }
    case "drag":
        guard desktop.count == 2 else { throw MacVisualError.input }
        let start = desktop[0],end = desktop[1]
        events = [try mouse(.leftMouseDown,start)]
        for step in 1...8 {
            let t = CGFloat(step)/8
            let p = CGPoint(x:start.x+(end.x-start.x)*t,y:start.y+(end.y-start.y)*t)
            guard pointOwned(p,frame:frame) else { throw MacVisualError.changed }
            events.append(try mouse(.leftMouseDragged,p))
        }
        events.append(try mouse(.leftMouseUp,end))
    case "scroll_view":
        guard let p = desktop.first,let event = CGEvent(scrollWheelEvent2Source:source,units:.line,wheelCount:1,
                                                        wheel1:proposal.direction == "down" ? -4 : 4,wheel2:0,wheel3:0) else { throw MacVisualError.input }
        event.location = p; events = [event]
    case "key":
        guard let (code,flags) = macKeys[proposal.key],
              let down = CGEvent(keyboardEventSource:source,virtualKey:code,keyDown:true),
              let up = CGEvent(keyboardEventSource:source,virtualKey:code,keyDown:false) else { throw MacVisualError.input }
        down.flags = flags; up.flags = flags; events = [down,up]
    case "type_text":
        guard !proposal.text.isEmpty,proposal.text.utf16.count <= 2000,
              !proposal.text.unicodeScalars.contains(where:{$0.value < 32 || $0.value == 127}) else { throw MacVisualError.input }
        // Keep grapheme clusters intact and avoid pasteboard access.
        for char in proposal.text {
            let units = Array(String(char).utf16)
            guard let down = CGEvent(keyboardEventSource:source,virtualKey:0,keyDown:true),
                  let up = CGEvent(keyboardEventSource:source,virtualKey:0,keyDown:false) else { throw MacVisualError.input }
            units.withUnsafeBufferPointer { ptr in down.keyboardSetUnicodeString(stringLength:units.count,unicodeString:ptr.baseAddress) }
            events += [down,up]
        }
    default: throw MacVisualError.input
    }
    guard !events.isEmpty,macFrontmost(app),macKeyboardAvailable() else { throw MacVisualError.changed }
    // Clicks/drag/keys remain atomic pairs. Long text yields to emergency
    // stop between groups of eight complete down/up pairs.
    if proposal.action == "type_text" {
        postInBatches(events,batchSize:16,canContinue:{
            guard canContinue(),macFrontmost(app),macKeyboardAvailable(),
                  let front=frontWindow(pid),front.0 == frame.windowID,front.1 == frame.bounds else { return false }
            return true
        },post:{$0.postToPid(pid)},completion:completion)
    } else {
        guard canContinue() else { completion(false); return }
        for event in events { event.postToPid(pid) }
        completion(true)
    }
}

func macVisualTests() {
    let sample = [UInt8](repeating:120,count:4096)
    let item = MacOCR(text:"Send",x:500,y:300)
    func frame(_ values:[UInt8],_ text:MacOCR? = nil,_ id:CGWindowID = 42) -> MacFrame {
        MacFrame(windowID:id,pid:123,title:"Test",bounds:CGRect(x:100,y:200,width:800,height:400),
                 width:800,height:400,jpeg:Data(),ocr:[text ?? item],sample:values)
    }
    let a = frame(sample)
    precondition(a.desktopPoint(CGPoint(x:500,y:500)) == CGPoint(x:500,y:400))
    precondition(a.desktopPoint(CGPoint(x:1000,y:50)) == nil)
    precondition(a.consistent(with:frame(sample),points:[item.point]))
    var changed = sample; changed[19*64+32] = 180
    precondition(!a.consistent(with:frame(changed),points:[item.point]))
    precondition(!a.consistent(with:frame(sample,MacOCR(text:"Different recipient",x:500,y:300)),points:[]))
    precondition(!a.consistent(with:frame(sample,item,43),points:[]))
    precondition(macKeys["cmd+q"] == nil && macKeys["return"] != nil)
    print("Window-scoped coordinates, changed-target checks, and key allowlist passed")
}

// Exercise Apple's actual local OCR engine in CI without requesting permission
// or capturing the runner's desktop.
func macOCRTest() {
    _ = NSApplication.shared
    let width = 720,height = 160
    let rep = NSBitmapImageRep(bitmapDataPlanes:nil,pixelsWide:width,pixelsHigh:height,bitsPerSample:8,
                               samplesPerPixel:4,hasAlpha:true,isPlanar:false,colorSpaceName:.deviceRGB,bytesPerRow:0,bitsPerPixel:0)!
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep:rep)
    NSColor.white.setFill(); NSBezierPath(rect:CGRect(x:0,y:0,width:width,height:height)).fill()
    ("FLOKI VISUAL TEST" as NSString).draw(at:CGPoint(x:30,y:55),withAttributes:[.font:NSFont.systemFont(ofSize:42,weight:.bold),.foregroundColor:NSColor.black])
    NSGraphicsContext.restoreGraphicsState()
    guard let image = rep.cgImage,let lines = try? macOCR(image),lines.contains(where:{$0.text.uppercased().contains("FLOKI")}) else {
        fatalError("Local Vision OCR test failed")
    }
    print("Apple Vision recognized text in the real rendered image")
}
