// The simulator harness is never linked into the device build.
import SwiftUI
import DeltaCore
import GBADeltaCore

private final class Video: NSObject, VideoRendering {
    let videoBuffer: UnsafeMutablePointer<UInt8>? = .allocate(capacity: 240 * 160 * 4)
    var viewport = CGRect.zero
    var frames = 0
    func prepare() {}
    func processFrame() { frames += 1 }
    deinit { videoBuffer?.deallocate() }
}

@main
struct Smoke: App {
    private let documents = URL.documentsDirectory
    @SwiftUI.State private var started = false

    init() {
        UserDefaults.standard.set("IOS", forKey: "FireRedTrainer")
        UserDefaults.standard.set("127.0.0.1", forKey: "FireRedHost")
        UserDefaults.standard.set(ProcessInfo.processInfo.environment["WORLD_PORT"], forKey: "FireRedPort")
    }

    var body: some Scene {
        WindowGroup {
            FireRedConnectionView { _ in }
                .task {
                    guard !started else { return }
                    started = true
                    do {
                        try await run()
                        try report("PASS")
                    } catch {
                        try? report("FAIL \(error)")
                    }
                }
        }
    }

    func report(_ status: String) throws {
        try status.write(to: documents.appendingPathComponent("result"), atomically: true, encoding: .utf8)
    }

    func require(_ test: Bool, _ reason: String) throws {
        if !test {
            throw NSError(domain: "Smoke", code: 1, userInfo: [NSLocalizedDescriptionKey: reason])
        }
    }

    @MainActor func run() async throws {
        var events: [String] = []
        func trace(_ event: String) {
            events.append("\(Date().timeIntervalSince1970) \(event) \(GBAEmulatorBridge.fireRedStatus())")
        }
        defer {
            try? events.joined(separator: "\n").write(to: documents.appendingPathComponent("trace"),
                                                       atomically: true, encoding: .utf8)
        }
        let port = Int(ProcessInfo.processInfo.environment["WORLD_PORT"]!)!
        try require(WorldEndpoint("100.64.0.1")?.port == 8765, "Incorrect default port")
        try require(WorldEndpoint("100.64.0.1:1")?.port == 1, "Rejected minimum port")
        try require(WorldEndpoint("100.64.0.1:65535")?.port == 65535, "Rejected maximum port")
        for input in ["", "256.1.2.3", "100.64.0.1:", "100.64.0.1:0",
                      "100.64.0.1:65536", "100.64.0.1:+8765", "100.64.0.1:8765:1"] {
            try require(WorldEndpoint(input) == nil, "Accepted invalid endpoint \(input)")
        }
        guard let endpoint = WorldEndpoint(" 127.0.0.1:\(port)\n") else {
            throw NSError(domain: "Smoke", code: 1,
                          userInfo: [NSLocalizedDescriptionKey: "Could not parse pasted endpoint"])
        }
        let core = GBA.core.emulatorBridge
        let output = Video()
        core.videoRenderer = output
        let program = Bundle.main.url(forResource: "mailbox", withExtension: "gba")!
        core.start(withGameURL: program)
        defer { core.stop() }

        let original = Data((0..<131072).map { UInt8(truncatingIfNeeded: $0 * 17) })
        let source = documents.appendingPathComponent("input.sav")
        let saved = documents.appendingPathComponent("output.sav")
        try original.write(to: source)
        core.loadGameSave(from: source)
        for _ in 0..<20 { core.runFrame(processVideo: true) }
        try require(output.frames >= 20, "No game frames")
        try require(GBAEmulatorBridge.fireRedStatus() == "Offline", "Unexpected auto-connect")
        core.saveGameSave(to: saved)
        try require(try Data(contentsOf: saved) == original, "Cartridge save mismatch")

        func peerX() -> UInt8? {
            // The Delta core maps EWRAM after the 32 KiB of internal RAM.
            core.readMemory?(at: 0x8000 + 0x397e8 + 33, size: 1)?.first
        }
        func rosterReady() -> Bool {
            // The PC joined first, so its colour is zero. Bit 7 marks a live battle.
            let count = core.readMemory?(at: 0x8000 + 0x39d78 + 8, size: 1)?.first
            let tag = core.readMemory?(at: 0x8000 + 0x39d78 + 204, size: 8)
            return count == 2 && tag == Data([0x50, 0x43, 0, 0, 0, 0, 0, 0x80])
        }
        func waitForDesktop(_ stage: String) async throws {
            var previousStatus = ""
            for _ in 0..<500 {
                core.runFrame(processVideo: true)
                let status = GBAEmulatorBridge.fireRedStatus()
                if status != previousStatus {
                    trace(stage)
                    previousStatus = status
                }
                if GBAEmulatorBridge.fireRedPeerCount() == 1 && peerX() == 12 && rosterReady() { return }
                try await Task.sleep(for: .milliseconds(20))
            }
            try require(false, "Missing desktop peer or battle tag. \(GBAEmulatorBridge.fireRedStatus())")
        }
        try require(GBAEmulatorBridge.configureFireRed(host: endpoint.host, port: Int(endpoint.port),
                                                      trainer: "IOS", avatar: 0), "Cannot configure")
        try await waitForDesktop("joining")
        core.pause()
        trace("paused")
        try report("MENU")
        for _ in 0..<16 {
            GBAEmulatorBridge.serviceFireRedMenu()
            try require(GBAEmulatorBridge.fireRedPeerCount() == 1, "Menu dropped session")
            try await Task.sleep(for: .milliseconds(500))
        }
        trace("suspending")
        GBAEmulatorBridge.suspendFireRed()
        try require(GBAEmulatorBridge.fireRedPeerCount() == -1, "Session still open")
        core.resume()
        try await waitForDesktop("resuming")
        trace("disconnecting")
        GBAEmulatorBridge.disconnectFireRed()
        core.runFrame(processVideo: true)
        try require(peerX() == 0 && GBAEmulatorBridge.fireRedStatus() == "Offline", "Stale peer")
    }
}
