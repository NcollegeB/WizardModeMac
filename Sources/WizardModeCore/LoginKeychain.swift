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
    public init(service: String = LoginKeychain.defaultService) { self.service = service }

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

    /// The status tells a missing item (errSecItemNotFound) from a refused one. macOS ties an item to the
    /// exact build that saved it, so a rebuilt app is asked again or refused.
    public func loadWithStatus() -> (login: GameLogin?, status: OSStatus) {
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
