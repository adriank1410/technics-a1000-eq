// rfcomm_bridge.swift – RFCOMM (SPP) bridge for macOS, used by the a1000eq tool.
// Plays the same role as the Windows bridge in feiudfyg/technics-rev.
//
// Build (Xcode Command Line Tools), from the repository root:
//   swiftc -O -framework IOBluetooth -framework Foundation bridge/rfcomm_bridge.swift -o bridge/rfcomm_bridge
//
// Usage:
//   ./rfcomm_bridge list   AA:BB:CC:DD:EE:FF
//   ./rfcomm_bridge bridge AA:BB:CC:DD:EE:FF [uuid | --channel N]
//
// Same contract as the Windows bridge: stdout carries raw protocol bytes only,
// diagnostics go to stderr, stdin bytes are written to the RFCOMM channel.
// The bridge itself never interprets or generates protocol data.

import Foundation
import IOBluetooth

let defaultUuid = "00000000-0000-0000-0099-AABBCCDDEEFF"

func err(_ s: String) {
    FileHandle.standardError.write((s + "\n").data(using: .utf8)!)
}

func uuidBytes(_ s: String) -> [UInt8]? {
    let hex = s.replacingOccurrences(of: "-", with: "")
    guard hex.count == 32 else { return nil }
    var out: [UInt8] = []
    var idx = hex.startIndex
    for _ in 0..<16 {
        let next = hex.index(idx, offsetBy: 2)
        guard let b = UInt8(hex[idx..<next], radix: 16) else { return nil }
        out.append(b)
        idx = next
    }
    return out
}

func pumpRunLoop(_ seconds: Double) {
    RunLoop.current.run(until: Date(timeIntervalSinceNow: seconds))
}

let args = CommandLine.arguments
guard args.count >= 3 else {
    err("usage: rfcomm_bridge list <mac> | rfcomm_bridge bridge <mac> [uuid | --channel N]")
    exit(2)
}
let mode = args[1].lowercased()
let mac = args[2].replacingOccurrences(of: "-", with: ":")

guard let device = IOBluetoothDevice(addressString: mac) else {
    err("device not found: \(mac)")
    exit(3)
}
err("device: \(device.name ?? "?") \(device.addressString ?? mac) paired=\(device.isPaired()) connected=\(device.isConnected())")

// Fresh SDP query; services are cached after pairing, but refresh to be safe.
let before = device.getLastServicesUpdate()
let sdp = device.performSDPQuery(nil)
if sdp == kIOReturnSuccess {
    let deadline = Date(timeIntervalSinceNow: 10)
    while Date() < deadline {
        pumpRunLoop(0.2)
        if let now = device.getLastServicesUpdate(), now != before { break }
    }
} else {
    err("SDP query could not start (0x\(String(UInt32(bitPattern: sdp), radix: 16))), using cached services")
}

let records = (device.services as? [IOBluetoothSDPServiceRecord]) ?? []

func channelOf(_ r: IOBluetoothSDPServiceRecord) -> BluetoothRFCOMMChannelID? {
    var ch: BluetoothRFCOMMChannelID = 0
    return r.getRFCOMMChannelID(&ch) == kIOReturnSuccess ? ch : nil
}

func uuidsOf(_ r: IOBluetoothSDPServiceRecord) -> String {
    // Attribute 0x0001 = ServiceClassIDList
    guard let el = r.getAttributeDataElement(0x0001),
          let arr = el.getArrayValue() as? [IOBluetoothSDPDataElement] else { return "-" }
    let ids: [String] = arr.compactMap { e in
        guard let u = e.getUUIDValue() else { return nil }
        return (u as Data).map { String(format: "%02x", $0) }.joined()
    }
    return ids.isEmpty ? "-" : ids.joined(separator: ",")
}

if mode == "list" {
    for r in records {
        let ch = channelOf(r).map { String($0) } ?? "-"
        err("service: \(r.getServiceName() ?? "(no name)") rfcomm=\(ch) uuid=\(uuidsOf(r))")
    }
    exit(0)
}
guard mode == "bridge" else { err("unknown command"); exit(2) }

var channelID: BluetoothRFCOMMChannelID? = nil
if args.count >= 5 && args[3] == "--channel" {
    guard let ch = BluetoothRFCOMMChannelID(args[4]) else { err("bad channel: \(args[4])"); exit(2) }
    channelID = ch
} else {
    let uuidStr = args.count >= 4 ? args[3] : defaultUuid
    guard var bytes = uuidBytes(uuidStr) else {
        err("bad uuid: \(uuidStr)"); exit(2)
    }
    let sdpUuid: IOBluetoothSDPUUID = IOBluetoothSDPUUID(bytes: &bytes, length: 16)
    for r in records where r.hasService(from: [sdpUuid]) {
        if let ch = channelOf(r) { channelID = ch; break }
    }
    if channelID == nil {
        err("service not found: \(uuidStr)")
        for r in records {
            err("available: \(r.getServiceName() ?? "(no name)") rfcomm=\(channelOf(r).map { String($0) } ?? "-")")
        }
        exit(4)
    }
}

final class Delegate: NSObject, IOBluetoothRFCOMMChannelDelegate {
    func rfcommChannelData(_ rfcommChannel: IOBluetoothRFCOMMChannel!,
                           data dataPointer: UnsafeMutableRawPointer!, length dataLength: Int) {
        FileHandle.standardOutput.write(Data(bytes: dataPointer, count: dataLength))
    }
    func rfcommChannelClosed(_ rfcommChannel: IOBluetoothRFCOMMChannel!) {
        err("channel closed")
        exit(0)
    }
}

let delegate = Delegate()
var channel: IOBluetoothRFCOMMChannel? = nil
let rc = device.openRFCOMMChannelSync(&channel, withChannelID: channelID!, delegate: delegate)
guard rc == kIOReturnSuccess, let ch = channel else {
    err("connect failed: 0x\(String(UInt32(bitPattern: rc), radix: 16)) channel=\(channelID!)")
    exit(5)
}
err("connected: \(device.name ?? "?") rfcomm=\(channelID!) mtu=\(ch.getMTU())")

// stdin -> RFCOMM. IOBluetooth is not thread-safe, so writes run on the main run loop.
Thread.detachNewThread {
    let input = FileHandle.standardInput
    while true {
        let data = input.availableData
        if data.isEmpty {
            DispatchQueue.main.async { _ = ch.close(); exit(0) }
            return
        }
        DispatchQueue.main.async {
            let mtu = max(Int(ch.getMTU()), 1)
            var offset = 0
            while offset < data.count {
                let n = min(mtu, data.count - offset)
                var chunk = [UInt8](data[offset..<(offset + n)])
                let w = ch.writeSync(&chunk, length: UInt16(n))
                if w != kIOReturnSuccess { err("write failed: 0x\(String(UInt32(bitPattern: w), radix: 16))"); _ = ch.close(); exit(6) }
                offset += n
            }
        }
    }
}

signal(SIGTERM) { _ in exit(0) }
RunLoop.main.run()
