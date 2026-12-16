// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import Network
import GBADeltaCore

struct WorldEndpoint {
    let host: String
    let address: IPv4Address
    let port: UInt16

    init?(_ input: String) {
        let parts = input.trimmingCharacters(in: .whitespacesAndNewlines)
            .split(separator: ":", omittingEmptySubsequences: false)
        guard (1...2).contains(parts.count), let first = parts.first,
              let address = IPv4Address(String(first)) else { return nil }
        let portText = parts.count == 2 ? parts[1] : "8765"
        guard portText.utf8.allSatisfy({ (48...57).contains($0) }),
              let port = UInt16(portText), port > 0 else { return nil }
        self.host = String(first)
        self.address = address
        self.port = port
    }
}

/// A TCP check never sends a hello or creates a second trainer on the server.
@MainActor
private final class ServerCheck: ObservableObject {
    @Published private(set) var message: String?
    @Published private(set) var running = false
    private var connection: NWConnection?

    func cancel() {
        connection?.stateUpdateHandler = nil
        connection?.cancel()
        connection = nil
        running = false
        message = nil
    }

    private func finish(_ probe: NWConnection, _ result: String) {
        guard connection === probe else { return }
        cancel()
        message = result
    }

    func test(_ endpoint: WorldEndpoint) {
        cancel()
        guard let port = NWEndpoint.Port(rawValue: endpoint.port) else { return }
        let probe = NWConnection(host: .ipv4(endpoint.address), port: port, using: .tcp)
        connection = probe
        running = true
        probe.stateUpdateHandler = { [weak self, weak probe] state in
            DispatchQueue.main.async {
                guard let self, let probe else { return }
                switch state {
                case .ready:
                    self.finish(probe, "TCP port reached. Join the world to check the game connection.")
                case .failed:
                    self.finish(probe, "Cannot reach the port. Check Tailscale and the PC server.")
                default: break
                }
            }
        }
        probe.start(queue: .main)
        DispatchQueue.main.asyncAfter(deadline: .now() + 6) { [weak self, weak probe] in
            guard let self, let probe else { return }
            self.finish(probe, "Timed out. Check the shared PC in Tailscale, the server address and the firewall.")
        }
    }
}

@MainActor
struct FireRedConnectionView: View {
    private let close: (Bool) -> Void
    @StateObject private var probe = ServerCheck()
    @State private var server = FireRedConnectionView.savedServer
    @State private var name = UserDefaults.standard.string(forKey: "FireRedTrainer") ?? ""
    @State private var avatar = UserDefaults.standard.string(forKey: "FireRedAvatar") == "1" ? 1 : 0
    @State private var status = GBAEmulatorBridge.fireRedStatus()
    @State private var peers = GBAEmulatorBridge.fireRedPeerCount()
    @State private var error: String?

    init(close: @escaping (Bool) -> Void) {
        self.close = close
    }

    private static var savedServer: String {
        let settings = UserDefaults.standard
        let host = settings.string(forKey: "FireRedHost") ?? "100.70.120.34"
        let port = settings.string(forKey: "FireRedPort") ?? "8765"
        return "\(host):\(port)"
    }

    private var trainer: String { name.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var endpoint: WorldEndpoint? { WorldEndpoint(server) }
    private var canJoin: Bool { validTrainer && endpoint != nil }
    private var validTrainer: Bool {
        (1...7).contains(trainer.utf8.count) && trainer.allSatisfy {
            $0.isASCII && ($0.isLetter || $0.isNumber || $0 == "_" || $0 == "-")
        }
    }

    private var guidance: String {
        if peers == 0 { return "You’re the first trainer here. Ask your friend to join Kanto." }
        if peers > 0 { return "Meet on the same map. Face a trainer and press A to battle or trade. Open START → WATCH to see live battles." }
        if status == "Waiting for the FireRed multiplayer ROM" { return "Open the same multiplayer .gba as your friends." }
        if status == "Server: world_full" { return "All 20 places are taken. The game will retry automatically." }
        if status == "Server: already_online" { return "Your previous connection is still closing. The game will retry." }
        if status == "Waiting for the overworld" { return "Resume and get to a map where you can walk." }
        return "Keep Tailscale connected. You need access to the PC running the world server."
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    HStack {
                        Image(systemName: peers >= 0 ? "person.2.fill" : "network")
                            .foregroundStyle(peers >= 0 ? Color.green : Color.secondary)
                        VStack(alignment: .leading) {
                            Text("Kanto").font(.headline)
                            Text(status).font(.subheadline).foregroundStyle(.secondary)
                        }
                        Spacer()
                        if peers >= 0 { Text("\(peers + 1) / 20").monospacedDigit() }
                    }
                } footer: { Text(guidance) }

                Section {
                    TextField("Trainer name", text: $name)
                        .keyboardType(.asciiCapable).textInputAutocapitalization(.characters)
                        .autocorrectionDisabled()
                    Picker("Avatar", selection: $avatar) {
                        Text("Boy").tag(0)
                        Text("Girl").tag(1)
                    }
                    .pickerStyle(.segmented)
                } footer: {
                    Text("Your name appears above your trainer. Use 1–7 letters, numbers, underscores or hyphens. Kanto assigns your outfit colours.")
                }

                Section {
                    LabeledContent("Tailscale address") {
                        TextField("IPv4 address[:port]", text: $server)
                            .keyboardType(.numbersAndPunctuation)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                            .multilineTextAlignment(.trailing)
                    }
                    Button {
                        if let endpoint { probe.test(endpoint) }
                    } label: {
                        HStack {
                            Label("Test connection", systemImage: "network")
                            Spacer()
                            if probe.running { ProgressView() }
                        }
                    }
                    .disabled(endpoint == nil || probe.running)
                    if endpoint == nil {
                        Text("Enter an IPv4 address with an optional port from 1 to 65535.").foregroundStyle(.red)
                    } else if let result = probe.message {
                        Text(result).font(.footnote)
                    }
                } header: {
                    Text("World server")
                } footer: {
                    Text("Paste the address shown on the host PC. The default port is 8765.")
                }

                Section {
                    if let error { Text(error).foregroundStyle(.red) }
                    if peers < 0 {
                        Button("Connect & Resume", action: join)
                            .disabled(!canJoin)
                    } else {
                        Button("Resume game") { close(true) }
                    }
                    if status != "Offline" {
                        Button("Disconnect", role: .destructive) {
                            GBAEmulatorBridge.disconnectFireRed()
                            refresh()
                        }
                    }
                } footer: {
                    Text("Anyone in this world can watch your battle stats from START → WATCH. Leaving the app or loading a save state ends a live battle or trade.")
                }

                Section {
                    Link("FireRed Link source and build instructions",
                         destination: URL(string: "https://github.com/Arda-Duzbeyaz/pokefirered/tree/multiplayer/ios/mobile")!)
                        .font(.footnote)
                }
            }
            .scrollDismissesKeyboard(.interactively)
            .navigationTitle("Multiplayer")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Close") { close(false) } }
                if peers < 0 {
                    ToolbarItem(placement: .confirmationAction) {
                        Button("Connect", action: join).disabled(!canJoin)
                    }
                }
            }
            .onChange(of: server) { _, _ in probe.cancel() }
            .onDisappear { probe.cancel() }
            .task {
                while !Task.isCancelled {
                    refresh()
                    try? await Task.sleep(for: .milliseconds(500))
                }
            }
        }
    }

    private func refresh() {
        status = GBAEmulatorBridge.fireRedStatus()
        peers = GBAEmulatorBridge.fireRedPeerCount()
    }

    private func join() {
        guard let endpoint, validTrainer,
              GBAEmulatorBridge.configureFireRed(host: endpoint.host, port: Int(endpoint.port),
                                                 trainer: trainer, avatar: avatar)
        else {
            error = "Couldn’t start multiplayer. Check the details and available storage."
            return
        }
        let settings = UserDefaults.standard
        settings.set(endpoint.host, forKey: "FireRedHost")
        settings.set(String(endpoint.port), forKey: "FireRedPort")
        settings.set(trainer, forKey: "FireRedTrainer")
        settings.set(String(avatar), forKey: "FireRedAvatar")
        probe.cancel()
        close(true)
    }
}
