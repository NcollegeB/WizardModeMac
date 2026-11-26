import Foundation
import Security

/// The game login used for automatic start and crash recovery.
public struct GameLogin: Equatable, Sendable {
    public var username: String
    public var password: String
    public init(username: String, password: String) { self.username = username; self.password = password }

    /// The single line `Engine/engine.py --credentials-stdin` reads. It is written to a pipe, never to disk.
    public var engineLine: Data {
        let object = ["username": username, "password": password]
        var data = (try? JSONSerialization.data(withJSONObject: object, options: [.sortedKeys])) ?? Data("{}".utf8)
        data.append(0x0A)
        return data
    }
}

/// Keeps the login in the user's macOS Keychain. Nothing here writes it anywhere else.
public struct LoginKeychain: Sendable {
    public static let defaultService = "io.github.NcollegeB.WizardModeMac.login"
    public let service: String
    /// Off only in tests: a scratch item read through the tool would ask the person running them.
    public let readsThroughSecurityTool: Bool
    public init(service: String = LoginKeychain.defaultService, readsThroughSecurityTool: Bool = true) {
        self.service = service; self.readsThroughSecurityTool = readsThroughSecurityTool
    }

    private var query: [String: Any] { [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service] }

    public func save(_ login: GameLogin) throws {
        delete()
        var item = query
        item[kSecAttrAccount as String] = login.username
        item[kSecValueData as String] = Data(login.password.utf8)
        item[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        let status = SecItemAdd(item as CFDictionary, nil)
        guard status == errSecSuccess else { throw NSError(domain: NSOSStatusErrorDomain, code: Int(status)) }
    }

    /// The saved account name only. Does not read the password.
    public func savedUsername() -> String? {
        var request = query
        request[kSecReturnAttributes as String] = true
        request[kSecMatchLimit as String] = kSecMatchLimitOne
        var result: CFTypeRef?
        guard SecItemCopyMatching(request as CFDictionary, &result) == errSecSuccess,
              let attributes = result as? [String: Any] else { return nil }
        return attributes[kSecAttrAccount as String] as? String
    }

    public func load() -> GameLogin? { loadWithStatus().login }

    /// The status tells a missing item (errSecItemNotFound) from a refused one.
    ///
    /// The password is read through Apple's own `security` tool. macOS ties a Keychain item to the
    /// apps allowed to read it, and this ad-hoc signed app is a new app after every rebuild (and
    /// every automatic update), so each one asked for "Always Allow" again (user, 2026-11-26: "it
    /// just keeps making me hit always allow"). The tool never changes, so one Always Allow for it
    /// lasts. The password comes back on a pipe and goes on to the engine's pipe, never to disk.
    /// The app's own read stays as the fallback.
    public func loadWithStatus() -> (login: GameLogin?, status: OSStatus) {
        if readsThroughSecurityTool, let username = savedUsername(), !username.isEmpty,
           let password = Self.passwordThroughSecurityTool(service: service, account: username), !password.isEmpty {
            return (GameLogin(username: username, password: password), errSecSuccess)
        }
        return loadDirectly()
    }

    /// `/usr/bin/security find-generic-password -s <service> -a <account> -w`: the password, or nil
    /// when the tool fails (no item, or Deny pressed).
    static func passwordThroughSecurityTool(service: String, account: String,
                                            tool: String = "/usr/bin/security") -> String? {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: tool)
        process.arguments = ["find-generic-password", "-s", service, "-a", account, "-w"]
        let output = Pipe()
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        do { try process.run() } catch { return nil }
        let data = output.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        guard process.terminationStatus == 0 else { return nil }
        return passwordLine(data)
    }

    /// The tool's output without its closing newline.
    static func passwordLine(_ data: Data) -> String? {
        guard var text = String(data: data, encoding: .utf8) else { return nil }
        if text.hasSuffix("\n") { text.removeLast() }
        return text
    }

    private func loadDirectly() -> (login: GameLogin?, status: OSStatus) {
        var request = query
        request[kSecReturnAttributes as String] = true
        request[kSecReturnData as String] = true
        request[kSecMatchLimit as String] = kSecMatchLimitOne
        var result: CFTypeRef?
        let status = SecItemCopyMatching(request as CFDictionary, &result)
        guard status == errSecSuccess,
              let item = result as? [String: Any],
              let username = item[kSecAttrAccount as String] as? String,
              let data = item[kSecValueData as String] as? Data,
              let password = String(data: data, encoding: .utf8), !username.isEmpty, !password.isEmpty else { return (nil, status) }
        return (GameLogin(username: username, password: password), status)
    }

    public func delete() { SecItemDelete(query as CFDictionary) }
}
