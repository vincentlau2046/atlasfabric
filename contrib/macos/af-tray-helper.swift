// af-tray-helper.swift — AtlasFabric 桌面托盘伴侣（darwin，块12 O6 S3）
//
// 供应链形态（R-O6-1 评审裁定）：本源码入仓可审计；二进制由 Mac 端
// （darwin owner）一次性编译后连同 sha256 + build-info manifest 独立 PR
// 入库；运行时树位置 atlasfabric_gateway/_native/af-tray-helper。
//
// 线格式（tray_protocol.py 单一事实源，v1）：
// - stdin（UTF-8、换行分帧）：{"v":1,"type":"state","state":"running|
//   degraded|stopped","owned":bool,"menu":[{"id":…,"label":…,"action":…}]}
// - stdout：{"v":1,"type":"event","action":…}（动作闭合集见 Python 面）
// - stdin EOF = 退出（Python 侧生命周期耦合：管道关闭即随行）。
//
// 菜单文案/控制权分型归 Python 侧（本助手哑渲染——R-O6-3/R-O6-4：
// 不控制非自有网关、菜单永不展示密钥，均由 Python 菜单模型保证）。
// 编译：swiftc -O af-tray-helper.swift -o af-tray-helper（build-info
// manifest 记录 swiftc 版本 + 完整命令 + 本文件 sha256）。

import AppKit

// ---------- 线格式模型（v1，与 tray_protocol.py 对齐） ----------

struct MenuItem: Decodable {
    let id: Int
    let label: String
    let action: String
}

struct StateLine: Decodable {
    let v: Int
    let type: String
    let state: String
    let owned: Bool
    let menu: [MenuItem]
}

struct EventLine: Encodable {
    let v = 1
    let type = "event"
    let action: String
}

// 三态图标（SF Symbols 系统符号——不随包携带图像制品；与 Python 面的
// freedesktop 图标名解耦：darw 在场即本助手渲染，无需主题图标包）。
let stateSymbols: [String: String] = [
    "running": "network",
    "degraded": "exclamationmark.triangle",
    "stopped": "power",
]

// ---------- 菜单动作回传 ----------

final class TrayTarget: NSObject {
    weak var helper: AppDelegate?
    @objc func itemClicked(_ sender: NSMenuItem) {
        guard let action = sender.representedObject as? String else { return }
        helper?.emit(action: action)
    }
}

// ---------- 主循环 ----------

final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate {
    var statusItem: NSStatusItem?
    let target = TrayTarget()
    var menuActions: [Int: String] = [:]  // dbusmenu id → action 键

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)  // 无 Dock 图标（托盘伴侣）
        target.helper = self
        let item = NSStatusBar.system.statusItem(
            withLength: NSStatusItem.variableLength)
        item.button?.image = NSImage(systemSymbolName: "power",
                                     accessibilityDescription: "AtlasFabric")
        item.menu = NSMenu()
        item.menu?.delegate = self
        statusItem = item
        startReadingStdin()
    }

    func emit(action: String) {
        guard let data = try? JSONEncoder().encode(EventLine(action: action))
        else { return }
        FileHandle.standardOutput.write(data)
        FileHandle.standardOutput.write(Data("\n".utf8))
        if action == "quit_tray" {
            NSApp.terminate(nil)  // Python 侧 quit 事件循环随即收尾（关 stdin）
        }
    }

    // 状态行应用：图标三态 + 菜单整体重建（菜单模型随状态行推送——哑渲染）
    func apply(stateLine: StateLine) {
        guard let symbol = stateSymbols[stateLine.state] else { return }
        if let button = statusItem?.button {
            button.image = NSImage(systemSymbolName: symbol,
                                   accessibilityDescription: "AtlasFabric")
        }
        rebuildMenu(stateLine.menu)
    }

    func rebuildMenu(_ items: [MenuItem]) {
        guard let menu = statusItem?.menu else { return }
        menu.removeAllItems()
        menuActions.removeAll()
        for m in items {
            let it = NSMenuItem(title: m.label, action: #selector(TrayTarget.itemClicked(_:)),
                                keyEquivalent: "")
            it.target = target
            it.representedObject = m.action
            it.tag = m.id
            menu.addItem(it)
            menuActions[m.id] = m.action
        }
    }

    func menuWillOpen(_ menu: NSMenu) {
        // 菜单打开无需向 Python 侧通报（v1 无此事件；预留扩展位）
    }

    // stdin 行读取（readabilityHandler 后台线程 → 主队列应用/退出）
    func startReadingStdin() {
        let stdin = FileHandle.standardInput
        var buffer = Data()
        stdin.readabilityHandler = { handle in
            let chunk = handle.availableData
            if chunk.isEmpty {  // EOF：Python 侧关闭管道 → 随行退出
                DispatchQueue.main.async { NSApp.terminate(nil) }
                handle.readabilityHandler = nil
                return
            }
            buffer.append(chunk)
            while let nl = buffer.firstIndex(of: UInt8(ascii: "\n")) {
                let lineData = buffer.subdata(in: buffer.startIndex..<nl)
                buffer.removeSubrange(buffer.startIndex...nl)
                guard let line = String(data: lineData, encoding: .utf8),
                      let data = line.data(using: .utf8),
                      let stateLine = try? JSONDecoder().decode(StateLine.self,
                                                                from: data),
                      stateLine.v == 1, stateLine.type == "state"
                else { continue }  // 畸形/版本不符行 fail-soft（沿协议面）
                DispatchQueue.main.async { self.apply(stateLine: stateLine) }
            }
        }
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.run()
