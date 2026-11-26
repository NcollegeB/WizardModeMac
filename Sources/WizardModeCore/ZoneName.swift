import Foundation

/// Zone paths as the game names them ("WizardCity/WC_Streets/WC_Unicorn",
/// "Krokotopia/KT_Hub") in words for the window.
public enum ZoneName {
    /// "WC_OldeTown" → "Olde Town", "KT_Hub" → "Hub", "WizardCity" → "Wizard City". Every
    /// world puts its own short code in front of its zone names, so any code of up to four
    /// capitals or digits followed by "_" or "-" is dropped, not only Wizard City's.
    public static func words(_ raw: String) -> String {
        var name = Substring(raw)
        if let cut = name.firstIndex(where: { $0 == "_" || $0 == "-" }) {
            let code = name[name.startIndex..<cut]
            let rest = name[name.index(after: cut)...]
            if (1...4).contains(code.count), code.allSatisfy({ $0.isUppercase || $0.isNumber }), !rest.isEmpty { name = rest }
        }
        let spaced = name.replacingOccurrences(of: "_", with: " ")
        var out = ""
        for character in spaced {
            if character.isUppercase, let previous = out.last, previous.isLowercase { out.append(" ") }
            out.append(character)
        }
        return out
    }
}
