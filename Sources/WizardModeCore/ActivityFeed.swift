import Foundation

/// One line of the live activity log in the app window.
public struct ActivityEntry: Identifiable, Equatable, Sendable {
    public enum Category: String, CaseIterable, Sendable {
        case movement, combat, quest, health, input, hook, engine, problem
    }

    public let id: Int
    /// When it last happened. A folded entry keeps the time of its latest repeat.
    public var date: Date
    public let category: Category
    public var title: String
    public var detail: String
    /// Repeats of the same entry a few seconds apart fold into one line with a count.
    public var count: Int
    let foldKey: String?
}

/// What a raw line from the engine means, before it is dated and numbered.
public struct ActivityLine: Equatable, Sendable {
    public var category: ActivityEntry.Category
    public var title: String
    public var detail: String
    public var foldKey: String?

    public init(_ category: ActivityEntry.Category, _ title: String, _ detail: String = "", fold foldKey: String? = nil) {
        self.category = category; self.title = title; self.detail = detail; self.foldKey = foldKey
    }
}

/// Turns the engine's two logs into readable lines:
/// - `run/actions.log`, the flight recorder in `Engine/mac_adapter.py`: every key, click, teleport,
///   walk and code write sent to the client, as `HH:MM:SS.mmm kind key=value ...` (UTC, no date).
/// - `run/events.jsonl`, the engine's events: quest steps, duels, combat plans, health, login.
public enum ActivityText {
    // MARK: actions.log

    /// `19:37:11.831 teleport zone=WizardCity/WC_Hub start=(-584,472,-28) to=(1391,-3650,-30) distance=4571`
    /// gives the UTC time of day in seconds, the kind and the fields in order.
    public static func parseAction(_ line: String) -> (seconds: Double, kind: String, fields: [(String, String)])? {
        let tokens = line.split(separator: " ", omittingEmptySubsequences: true).map(String.init)
        guard tokens.count >= 2, let seconds = timeOfDay(tokens[0]) else { return nil }
        var fields: [(String, String)] = []
        for token in tokens.dropFirst(2) {
            if let equals = token.firstIndex(of: "="), equals != token.startIndex {
                fields.append((String(token[..<equals]), String(token[token.index(after: equals)...])))
            } else if !fields.isEmpty {
                // A value with spaces in it: keep it whole.
                fields[fields.count - 1].1 += " " + token
            }
        }
        return (seconds, tokens[1], fields)
    }

    static func timeOfDay(_ text: String) -> Double? {
        let parts = text.split(separator: ":")
        guard parts.count == 3, let hours = Double(parts[0]), let minutes = Double(parts[1]), let seconds = Double(parts[2]),
              (0..<24).contains(hours), (0..<60).contains(minutes), seconds >= 0, seconds < 61 else { return nil }
        return hours * 3600 + minutes * 60 + seconds
    }

    /// `memory` and `date` tell a hook being installed at attach from game code being put back at detach.
    public static func describeAction(kind: String, fields: [(String, String)], memory: Memory = Memory(),
                                      date: Date = Date()) -> ActivityLine {
        var value: [String: String] = [:]
        for (key, text) in fields { value[key] = text }
        switch kind {
        case "teleport":
            let zone = value["zone"].flatMap(prettyZone)
            let distance = value["distance"].map { "\($0) units" }
            return ActivityLine(.movement, "Teleport to \(point(value["to"]))",
                                join([zone, distance, value["start"].map { "from \(point($0))" }]))
        case "teleport_done":
            return ActivityLine(.movement, "Landed at \(point(value["at"]))")
        case "teleport_refused":
            return ActivityLine(.problem, "Teleport pulled back by the game",
                                value["hold_seconds"].map { "Holding teleports for \(number($0)) s" } ?? "")
        case "teleport_skipped":
            let reason = value["reason"] ?? "skipped"
            return ActivityLine(.movement, "Teleport skipped: \(reason)", fold: "teleport_skipped|\(reason)")
        case "walk":
            return ActivityLine(.movement, "Walk \(point(value["start"])) → \(point(value["to"]))")
        case "walk_blocked":
            return ActivityLine(.movement, "Walk blocked", value["left"].map { "\($0) units short" } ?? "")
        case "walk_in":
            return ActivityLine(.movement, "Walk in to \(point(value["to"]))")
        case "lifted":
            return ActivityLine(.problem, "Lifted out from under the map", value["to"].map { "to \(point($0))" } ?? "")
        case "zone_change_held":
            return ActivityLine(.movement, "Waited before the next zone change",
                                join([value["key"].map { "key \($0)" }, value["seconds"].map { "\(number($0)) s" }]))
        case "key":
            let key = value["key"] ?? "?"
            let held = value["seconds"].flatMap(Double.init) ?? 0
            return ActivityLine(.input, "Key \(key)" + (keyMeaning[key].map { " (\($0))" } ?? ""),
                                held > 0 ? "held \(number(value["seconds"] ?? "")) s" : "",
                                fold: "key|\(key)|\(value["seconds"] ?? "")")
        case "click":
            let x = value["x"] ?? "?", y = value["y"] ?? "?"
            return ActivityLine(.input, "Click at (\(x), \(y))", "", fold: "click|\(x)|\(y)")
        case "code_write":
            let failed = value["ok"] == "False"
            let size = value["size"].map { "\($0) byte" + ($0 == "1" ? "" : "s") } ?? "code"
            let restoring = memory.restoringUntil.map { date <= $0 } ?? false
            let title = (restoring ? "Hook removed" : "Hook installed") + " (\(size))" + (failed ? ": write failed" : "")
            return ActivityLine(failed ? .problem : .hook, title,
                                value["address"].map { restoring ? "game code put back at \($0)" : "code written at \($0)" } ?? "")
        default:
            return ActivityLine(category(forKind: kind), humanize(kind),
                                join(fields.map { "\(humanize($0.0).lowercased()) \(clean($0.1))" }))
        }
    }

    static let keyMeaning: [String: String] = ["X": "interact", "ESC": "close", "SPACEBAR": "space"]

    // MARK: events.jsonl

    /// What the log has said so far about where the wizard is, so a status line only shows a change.
    public struct Memory: Equatable, Sendable {
        public var zone: String?
        public var objective: String?
        /// Code writes up to this time put the game's own code back (detach). Set by a stop,
        /// ended a few seconds after the engine reports it has detached.
        public var restoringUntil: Date?
        public init() {}
    }

    public static func parseEvent(_ line: String) -> (date: Date, object: [String: Any])? {
        guard let data = line.data(using: .utf8),
              let object = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
              let stamp = object["t"] as? String, let date = parseDate(stamp) else { return nil }
        return (date, object)
    }

    private static let fractionalDates: ISO8601DateFormatter = {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return formatter
    }()
    private static let wholeSecondDates = ISO8601DateFormatter()

    static func parseDate(_ text: String) -> Date? {
        fractionalDates.date(from: text) ?? wholeSecondDates.date(from: text)
    }

    /// Nil for events that change nothing worth a line (most `state` heartbeats).
    public static func describeEvent(_ event: [String: Any], memory: inout Memory, date: Date = Date()) -> ActivityLine? {
        let kind = event["kind"] as? String ?? "event"
        switch kind {
        case "stop_requested", "engine_stop": memory.restoringUntil = .distantFuture
        case "closed": memory.restoringUntil = date.addingTimeInterval(5)
        // A new attach (or a game that is gone) ends any detach.
        case "engine_start", "starting_client", "login_submitted", "pressing_play", "relaunching", "client_lost":
            memory.restoringUntil = nil
        default: break
        }
        func text(_ key: String) -> String? {
            guard let value = event[key], !(value is NSNull) else { return nil }
            if let string = value as? String { return clean(string) }
            return clean(scalar(value) ?? "")
        }
        func int(_ key: String) -> Int? { (event[key] as? NSNumber)?.intValue }
        func health(_ key: String = "health") -> String? { int(key).map { "health \($0)" } }

        switch kind {
        case "state":
            var lines: [ActivityLine] = []
            if let raw = event["zone"] as? String, let zone = prettyZone(raw), raw != memory.zone {
                memory.zone = raw
                lines.append(ActivityLine(.movement, "Entered \(zone)"))
            }
            if let raw = event["objective"] as? String, let objective = cleanObjective(raw), objective != memory.objective {
                memory.objective = objective
                lines.append(ActivityLine(.quest, "Quest step: \(objective)"))
            }
            guard !lines.isEmpty else { return nil }
            // A zone change and a new objective in one heartbeat read best as one line.
            if lines.count == 2 { return ActivityLine(.quest, lines[1].title, lines[0].title) }
            return lines[0]
        case "engine_start":
            if let zone = event["zone"] as? String { memory.zone = zone }
            if let objective = (event["objective"] as? String).flatMap(cleanObjective) { memory.objective = objective }
            return ActivityLine(.engine, "Engine attached" + ((event["zone"] as? String).flatMap(prettyZone).map { " in \($0)" } ?? ""),
                                join([memory.objective, int("level").map { "level \($0)" }, health(), toggles(event)]))
        case "engine_stop":
            return ActivityLine(.engine, "Engine stopped" + (text("reason").map { ": \($0)" } ?? ""))
        case "stop_requested":
            return ActivityLine(.engine, "Stop requested" + (text("reason").map { " (\($0))" } ?? ""))
        case "closed":
            return ActivityLine(.engine, "Hooks restored and detached",
                                (event["game_running"] as? Bool) == false ? "the game was closed" : "")
        case "flags":
            return ActivityLine(.engine, "Toggles changed", toggles(event))
        case "combat_mode":
            return ActivityLine(.combat, "Combat style: \(text("mode").map(combatModeName) ?? "?")")
        case "combat_start":
            return ActivityLine(.combat, "Duel started", join([health(), (event["position"] as? String).map { "at \(point($0))" }]))
        case "combat_end":
            return ActivityLine(.combat, "Duel over", health() ?? "")
        case "combat_plan":
            let action = text("action") ?? "?"
            let card = text("card"), target = text("target")
            let title: String
            switch action {
            case "pass": title = "Pass this round"
            case "heal": title = "Heal with \(card ?? "a card")" + (target.map { " → \($0)" } ?? "")
            default: title = "Cast \(card ?? action)" + (target.map { " → \($0)" } ?? "")
            }
            return ActivityLine(.combat, title,
                                join([action == "pass" || action == "heal" ? nil : action, int("pips").map { "\($0) pip" + ($0 == 1 ? "" : "s") },
                                      health(), text("reason")]))
        case "combat_learned":
            let enemy = text("enemy") ?? "Enemy", school = text("school") ?? "?"
            let factor = (event["factor"] as? NSNumber)?.doubleValue
            return ActivityLine(.combat, "Learned \(enemy) takes \(factor.map { "\(Int(($0 * 100).rounded()))%" } ?? "?") from \(school.capitalized)",
                                join([int("expected").map { "expected \($0)" }, int("lost").map { "lost \($0)" }]))
        case "health_recovery_start":
            return ActivityLine(.health, "Recovering health", ratio(int("health"), int("max")))
        case "health_recovery_done":
            return ActivityLine(.health, "Health recovered", ratio(int("health"), int("max")))
        case "health_go_to_dorm":
            return ActivityLine(.health, "Going to the dorm to rest", health() ?? "")
        case "health_wisps":
            return ActivityLine(.health, "Looking for health wisps", join([int("count").map { "\($0) found" }, health()]))
        // Inside a dungeon or a small room (Engine/dungeon.py, the user, 2026-11-29).
        case "guard_first":
            return ActivityLine(.combat, "Fighting \(text("mob") ?? "the enemy") in the way first",
                                join([text("why"), int("away").map { "\($0) away" }, text("how")]))
        case "guard_not_engaged":
            return ActivityLine(.problem, "No fight started at \(text("mob") ?? "the enemy")", int("away").map { "\($0) away" } ?? "")
        case "guards_left_alone":
            return ActivityLine(.problem, "Enemies still in the way after \(int("fights") ?? 0) fights", "going on with the quest step")
        case "collectible_guarded":
            return ActivityLine(.combat, "Clearing the guards before picking up \(text("wanted") ?? "the item")")
        case "dungeon_entered":
            return ActivityLine(.movement, "Inside a dungeon", join([text("zone").flatMap(prettyZone), text("why")]))
        case "dungeon_left":
            return ActivityLine(.movement, "Out of the dungeon", join([text("zone").flatMap(prettyZone), text("how")]))
        case "dungeon_inner_zone", "zone_size", "guard_fight":
            return nil  // the zone line and the duel line say it
        case "defeat_respawn":
            return ActivityLine(.problem, "Defeated", join([text("zone").flatMap(prettyZone).map { "back in \($0)" }, health()]))
        case "defeat_plan":
            return ActivityLine(.health, text("do") == "rejoin" ? "Going back to the team's fight" : "Recovering before going on",
                                text("why") ?? "")
        case "health_rest_inside":
            return ActivityLine(.health, "Resting where he is, inside the dungeon", health() ?? "")
        case "fountain_used":
            return ActivityLine(.health, (event["healed"] as? Bool) == true ? "A fountain healed him" : "That fountain gave nothing",
                                health() ?? "")
        case "gear_plan":
            let swaps = (event["swaps"] as? [[String: Any]])?.compactMap { $0["equip"] as? String } ?? []
            return ActivityLine(.quest, swaps.isEmpty ? "Gear check: best gear is already on" : "Gear check: better gear found",
                                swaps.joined(separator: ", "))
        case "auto_equip_would":
            let swaps = (event["swaps"] as? [[String: Any]])?.compactMap { $0["equip"] as? String } ?? []
            return ActivityLine(.quest, "Dry run: would equip", swaps.joined(separator: ", "))
        case "auto_equip_start":
            return ActivityLine(.quest, "Opening the backpack to change gear")
        case "gear_equipped":
            let changes = (event["changes"] as? [Any])?.compactMap(scalar).joined(separator: ", ") ?? ""
            return ActivityLine(.quest, "Equipped \(text("item") ?? "an item")",
                                join([text("replaced").map { "instead of \($0)" }, changes.isEmpty ? nil : changes]))
        case "gear_undone":
            return ActivityLine(.problem, "Took \(text("item") ?? "an item") off again", text("why") ?? "")
        case "gear_equip_failed":
            return ActivityLine(.problem, "Could not equip \(text("item") ?? "an item")", text("why") ?? "")
        case "auto_equip_done":
            let changes = (event["changes"] as? [Any])?.compactMap(scalar).joined(separator: ", ") ?? ""
            return ActivityLine((event["complete"] as? Bool) == true ? .quest : .problem,
                                (event["complete"] as? Bool) == true ? "Gear change finished" : "Gear change did not finish",
                                join([changes.isEmpty ? nil : changes, text("why")]))
        case "gear_stats", "gear_row":
            return nil  // the same swap is told by "Equipped ..." a moment later
        case "potion_trip":
            if let vendor = text("vendor") {
                // This world's own vendor (Engine/heal_here.py), not the Commons'.
                return ActivityLine(.health, "Going to buy potions from \(vendor)", (event["vendor_zone"] as? String).flatMap(prettyZone) ?? "")
            }
            return ActivityLine(.health, "Going to buy potions", (event["zone"] as? String).flatMap(prettyZone) ?? "")
        case "potion_vendor_reached", "potion_vendor_missed", "waypoint_left", "potion_trip_recalled":
            return nil  // the trip's own lines tell it
        case "potion_vendor_unreached":
            return ActivityLine(.problem, "Could not reach \(text("vendor") ?? "the potion vendor")",
                                join([(event["zone"] as? String).flatMap(prettyZone), "another vendor next time"]))
        // Mark Location before a trip to heal or buy potions, Recall back after it (the user, 2026-11-29).
        case "waypoint_marked":
            return ActivityLine(.movement, "Marked this spot to come back to", (event["zone"] as? String).flatMap(prettyZone) ?? "")
        case "waypoint_not_marked":
            return ActivityLine(.movement, "Could not mark this spot", text("reason") ?? "")
        case "waypoint_recalled":
            return ActivityLine(.movement, "Recalled back to the marked spot", (event["zone"] as? String).flatMap(prettyZone) ?? "")
        case "waypoint_recall_failed":
            return ActivityLine(.problem, "Recall did not bring him back to the mark",
                                join([(event["zone"] as? String).flatMap(prettyZone), text("reason")]))
        case "potion_trip_done":
            return ActivityLine(.health, "Bought potions")
        case "potion_trip_gave_up":
            return ActivityLine(.problem, "Gave up buying potions",
                                join([int("gold").map { "\($0) gold" }, int("retry_in_minutes").map { "retry in \($0) min" }]))
        case "potion_buy_skipped":
            // Not enough gold for one potion at the price the vendor's window showed.
            let bought = int("bought") ?? 0
            return ActivityLine(.health, bought > 0 ? "Bought \(bought) potion\(bought == 1 ? "" : "s"), no gold for more" : "Not enough gold for potions",
                                join([int("gold").map { "\($0) gold" }, int("price").map { "a potion costs \($0)" }, text("where")]))
        case "potion_price_seen":
            return ActivityLine(.health, int("price").map { "Potion price: \($0) gold" } ?? "Potion price seen", int("level").map { "level \($0)" } ?? "")
        case "travel_to_quest_zone":
            return ActivityLine(.movement, "Travelling to \(text("place").map(titleCase) ?? "the quest zone")")
        case "travel_to_quest_zone_done":
            return ActivityLine(.movement, "Reached \(text("place").map(titleCase) ?? "the quest zone")",
                                (event["zone"] as? String).flatMap(prettyZone) ?? "")
        case "quest_menu_choice":
            return ActivityLine(.quest, "Picked quest \u{201C}\(text("chosen") ?? "?")\u{201D}",
                                (event["options"] as? [Any]).map { "from " + $0.compactMap(scalar).joined(separator: ", ") } ?? "")
        case "dialogue_settled":
            return ActivityLine(.quest, "Dialogue finished")
        case "zone_search":
            return ActivityLine(.quest, "Searching the zone", text("objective").flatMap(cleanObjective) ?? "")
        case "zone_search_done":
            return ActivityLine(.quest, "Zone search finished",
                                join([int("legs").map { "\($0) legs" }, int("seconds").map { "\($0) s" }]))
        case "zone_search_skipped":
            return ActivityLine(.quest, "Zone search skipped", text("objective").flatMap(cleanObjective) ?? "",
                                fold: "zone_search_skipped")
        case "membership_wall":
            // The user (2026-11-26): a clear line when he hits the paywall, since they will
            // then get a membership or switch to side quests.
            let place = text("place").flatMap(cleanObjective) ?? text("zone").flatMap(prettyZone) ?? "this area"
            return ActivityLine(.problem, "Membership paywall reached at \(place). Questing stopped.",
                                "Nothing was bought. Get a membership or switch to side quests.")
        case "collectible_found":
            return ActivityLine(.quest, "Found \(text("wanted") ?? "the quest item")",
                                (event["at"] as? String).map { "at \(point($0))" } ?? "")
        case "collectible_tried":
            return ActivityLine((event["taken"] as? Bool) == true ? .quest : .problem,
                                (event["taken"] as? Bool) == true ? "Picked up the quest item" : "Quest item not picked up")
        case "objective_outside_world":
            return ActivityLine(.quest, "Quest step leads out of this world, choosing a side quest instead",
                                text("objective").flatMap(cleanObjective) ?? "")
        case "side_quest_instead":
            // What he picks instead and why (user, 2026-11-27).
            let step = text("now").flatMap(cleanObjective)
            return ActivityLine(.quest, "Switched to \(text("quest") ?? "a side quest")" + (step.map { ": \($0)" } ?? ""),
                                join([text("how"), text("was").flatMap(cleanObjective).map { "instead of \($0)" }]))
        case "no_side_quest_left":
            return ActivityLine(.quest, "No side quest left here: asking NPCs for new ones",
                                text("was").flatMap(cleanObjective).map { "instead of \($0)" } ?? "")
        case "side_quest_found":
            return ActivityLine(.quest, "New quest from \(text("npc") ?? "an NPC")",
                                text("objective").flatMap(cleanObjective) ?? "")
        case "stuck_diagnosed":
            // The stall check's diagnosis (Engine/stuck_doctor.py): the cause and the way out, in words.
            return ActivityLine(.problem, "Stuck: " + (text("words") ?? text("cause") ?? "unknown cause"),
                                text("objective").flatMap(cleanObjective) ?? "")
        case "home_world_return":
            return ActivityLine(.movement, "Going back to his side-quest world through the dorm",
                                text("zone").flatMap(prettyZone).map { "from \($0)" } ?? "")
        case "world_trip":
            return ActivityLine(.movement, "Heading to \(text("name") ?? text("world").map(prettyWorld) ?? "another world") for its side quests",
                                "the dorm, then the Spiral door")
        case "world_trip_done":
            return ActivityLine(.movement, "Arrived in \(text("name") ?? text("world").map(prettyWorld) ?? "the chosen world")",
                                text("zone").flatMap(prettyZone) ?? "")
        case "world_trip_failed":
            return ActivityLine(.problem, "Could not reach \(text("name") ?? text("world").map(prettyWorld) ?? "the chosen world")", text("why") ?? "")
        case "info_box_closed":
            return ActivityLine(.engine, "Closed a message box", text("message") ?? "")
        case "released_stuck_modifiers":
            return ActivityLine(.hook, "Released a stuck modifier key",
                                (event["keys"] as? [Any]).map { $0.compactMap(scalar).joined(separator: ", ") } ?? "")
        case "ground_height_seeded":
            return ActivityLine(.hook, "Ground-height hook ready")
        case "engine_error", "task_error":
            return ActivityLine(.problem, kind == "task_error" ? "Error in \(text("task") ?? "a loop")" : "Engine error",
                                text("error") ?? "")
        default:
            var details: [String] = []
            for key in event.keys.sorted() where key != "t" && key != "kind" {
                guard let value = event[key], let shown = scalar(value) else { continue }
                details.append("\(humanize(key).lowercased()) \(key == "objective" ? cleanObjective(shown) ?? shown : clean(shown))")
            }
            return ActivityLine(category(forKind: kind), humanize(kind), String(join(details).prefix(220)))
        }
    }

    // MARK: helpers

    static func category(forKind kind: String) -> ActivityEntry.Category {
        let problems = ["error", "stalled", "stuck", "lost", "failed", "gave_up", "refused", "snapped_back", "under_the_map", "restarted"]
        if problems.contains(where: kind.contains) { return .problem }
        if kind.hasPrefix("combat") || kind.hasPrefix("team_up") || kind.hasPrefix("duel") { return .combat }
        if kind.hasPrefix("health") || kind.hasPrefix("potion") { return .health }
        if ["spell_", "quest", "zone_search", "collectible", "dialogue", "deck"].contains(where: kind.hasPrefix) { return .quest }
        if ["travel", "teleport", "walk", "leaving_dorm", "lifted", "zone"].contains(where: kind.hasPrefix) { return .movement }
        if kind.hasPrefix("key") || kind.hasPrefix("click") { return .input }
        if kind.hasPrefix("code_") || kind.hasPrefix("hook") { return .hook }
        return .engine
    }

    /// `spell_training_visit` → `Spell training visit`, `sideQuests` → `Side quests`.
    public static func humanize(_ raw: String) -> String {
        var words = ""
        for character in raw {
            if character == "_" || character == "-" { words.append(" "); continue }
            if character.isUppercase, let last = words.last, last.isLowercase { words.append(" ") }
            words.append(contentsOf: character.lowercased())
        }
        words = words.trimmingCharacters(in: .whitespaces)
        return words.prefix(1).uppercased() + words.dropFirst()
    }

    static func titleCase(_ text: String) -> String {
        text.split(separator: " ").map { $0.prefix(1).uppercased() + $0.dropFirst() }.joined(separator: " ")
    }

    static func combatModeName(_ mode: String) -> String {
        ["auto": "Balanced", "fast": "Fast", "safe": "Safe", "boss": "Boss"][mode] ?? mode.capitalized
    }

    /// "WizardCity/WC_Streets/WC_OldeTown" reads better as "Olde Town".
    /// "Wizard City" for "WizardCity", "Dragon Spire" for "DragonSpire".
    public static func prettyWorld(_ world: String) -> String {
        var out = ""
        for character in world {
            if character.isUppercase, let previous = out.last, previous.isLowercase { out.append(" ") }
            out.append(character)
        }
        return out
    }

    public static func prettyZone(_ zone: String) -> String? {
        guard let last = zone.split(separator: "/").last.map(String.init), !last.isEmpty else { return nil }
        let out = ZoneName.words(last)
        return out.isEmpty ? nil : out
    }

    /// The quest tracker text carries layout tags such as `<Yoffset;-8><image;...>`.
    public static func cleanObjective(_ objective: String) -> String? {
        var text = "", depth = 0
        for character in objective {
            if character == "<" { depth += 1 } else if character == ">" { depth = max(0, depth - 1) } else if depth == 0 { text.append(character) }
        }
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? nil : trimmed
    }

    /// Control characters and the game's layout tags do not belong in a log line.
    static func clean(_ text: String) -> String {
        if text.hasPrefix("<XYZ") { return point(text) }
        let visible = String(String.UnicodeScalarView(text.unicodeScalars.filter { !CharacterSet.controlCharacters.contains($0) }))
        return (cleanObjective(visible) ?? visible).trimmingCharacters(in: .whitespaces)
    }

    /// `(1391,-3650,-30)` or `<XYZ (485.41, -397.67, 0.007)>` → `(1391, -3650, -30)`.
    static func point(_ raw: String?) -> String {
        guard let raw else { return "?" }
        let numbers = raw.split(whereSeparator: { !"-0123456789.".contains($0) }).compactMap { Double($0) }
        guard numbers.count >= 2 else { return raw }
        // A position read mid-load can be garbage (-1.2e38 on 2026-11-25); Int() of that traps
        // and took the whole app down at launch while it read the action log.
        return "(" + numbers.prefix(3).map { wholeNumber($0) ?? "?" }.joined(separator: ", ") + ")"
    }

    /// `8.0` → `8`, `0.1` → `0.1`.
    static func number(_ raw: String) -> String {
        guard let value = Double(raw) else { return raw }
        return value == value.rounded() ? (wholeNumber(value) ?? String(format: "%g", value)) : String(format: "%g", value)
    }

    /// `1391.4` → `"1391"`; nil for values no Int can hold (NaN, infinities, garbage reads).
    static func wholeNumber(_ value: Double) -> String? {
        guard value.isFinite, abs(value) < 1e15 else { return nil }
        return String(Int(value.rounded()))
    }

    static func ratio(_ value: Int?, _ maximum: Int?) -> String {
        guard let value else { return "" }
        return maximum.map { "health \(value)/\($0)" } ?? "health \(value)"
    }

    static func toggles(_ event: [String: Any]) -> String {
        let names: [(String, String)] = [("questing", "Questing"), ("combat", "Combat"), ("dialogue", "Dialogue"),
                                         ("sideQuests", "Side quests"), ("potions", "Potions"), ("healthGuard", "Health guard")]
        var parts = names.compactMap { key, name in (event[key] as? Bool).map { "\(name) \($0 ? "on" : "off")" } }
        // Toggles added later (smart combat, spell training, ...) appear without code changes here.
        let known = Set(names.map(\.0) + ["foreground"])
        for key in event.keys.sorted() where !known.contains(key) {
            if let value = event[key] as? NSNumber, CFGetTypeID(value) == CFBooleanGetTypeID() {
                parts.append("\(humanize(key)) \(value.boolValue ? "on" : "off")")
            }
        }
        return parts.joined(separator: " · ")
    }

    static func scalar(_ value: Any) -> String? {
        if value is NSNull { return nil }
        if let string = value as? String { return string }
        if let number = value as? NSNumber {
            if CFGetTypeID(number) == CFBooleanGetTypeID() { return number.boolValue ? "yes" : "no" }
            let double = number.doubleValue
            return double == double.rounded() && abs(double) < 1e15 ? String(Int(double)) : String(format: "%.2f", double)
        }
        if let list = value as? [Any] {
            let items = list.compactMap { $0 is [Any] || $0 is [String: Any] ? nil : scalar($0) }
            return items.isEmpty ? nil : items.joined(separator: ", ")
        }
        return nil
    }

    static func join(_ parts: [String?]) -> String {
        parts.compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " · ")
    }
}

/// Reads a growing text file from where it left off, one whole line at a time.
public final class LogTail {
    public let url: URL
    private var offset: UInt64 = 0
    private var pending = Data()
    private var fileNumber: UInt64?

    public init(url: URL) { self.url = url }

    private func attributes() -> (size: UInt64, number: UInt64?, modified: Date?)? {
        guard let values = try? FileManager.default.attributesOfItem(atPath: url.path) else { return nil }
        return ((values[.size] as? NSNumber)?.uint64Value ?? 0, (values[.systemFileNumber] as? NSNumber)?.uint64Value,
                values[.modificationDate] as? Date)
    }

    /// The last `bytes` of the file as whole lines, and the file's modification time. Later reads start after them.
    public func backfill(bytes: Int) -> (lines: [String], modified: Date?, startedMidFile: Bool) {
        guard let info = attributes() else { offset = 0; pending = Data(); fileNumber = nil; return ([], nil, false) }
        fileNumber = info.number
        let start = info.size > UInt64(bytes) ? info.size - UInt64(bytes) : 0
        offset = start; pending = Data()
        var lines = readNew()
        // The first line was cut in half by starting mid-file.
        if start > 0, !lines.isEmpty { lines.removeFirst() }
        return (lines, info.modified, start > 0)
    }

    /// Whole lines added since the last read. Starts over if the file was replaced or truncated.
    public func readNew(limit: Int = 2 << 20) -> [String] {
        guard let info = attributes() else { offset = 0; pending = Data(); fileNumber = nil; return [] }
        if info.number != fileNumber || info.size < offset {
            fileNumber = info.number; offset = 0; pending = Data()
        }
        guard info.size > offset, let handle = try? FileHandle(forReadingFrom: url) else { return [] }
        defer { try? handle.close() }
        do {
            try handle.seek(toOffset: offset)
            let wanted = Int(min(info.size - offset, UInt64(limit)))
            guard let data = try handle.read(upToCount: wanted), !data.isEmpty else { return [] }
            offset += UInt64(data.count)
            pending.append(data)
        } catch { return [] }
        guard let lastNewline = pending.lastIndex(of: UInt8(ascii: "\n")) else { return [] }
        let complete = pending[pending.startIndex..<lastNewline]
        pending = Data(pending[pending.index(after: lastNewline)...])
        // The engine runs under Windows Python, so lines end in "\r\n": one Character in Swift, not "\n".
        return String(decoding: complete, as: UTF8.self).split(whereSeparator: \.isNewline).map(String.init)
    }
}

/// The live log: both engine files merged in time order, newest last, repeats folded.
public final class ActivityFeed {
    public private(set) var entries: [ActivityEntry] = []
    /// Goes up with every change, including a fold that only bumps a count.
    public private(set) var revision = 0
    public let limit: Int
    private let actions: LogTail
    private let events: LogTail
    private var memory = ActivityText.Memory()
    private var nextID = 1
    private static let foldWindow: TimeInterval = 15

    public init(runDirectory: URL, limit: Int = 1500) {
        actions = LogTail(url: runDirectory.appendingPathComponent("actions.log"))
        events = LogTail(url: runDirectory.appendingPathComponent("events.jsonl"))
        self.limit = limit
    }

    /// Fills the log with the recent past. Call once before `poll()`.
    public func start(now: Date = Date(), actionBytes: Int = 96 << 10, eventBytes: Int = 384 << 10) {
        let recentActions = actions.backfill(bytes: actionBytes)
        let recentEvents = events.backfill(bytes: eventBytes)
        let pastActions = Self.datedActions(recentActions.lines, endingAt: min(recentActions.modified ?? now, now))
        let pastEvents = recentEvents.lines.compactMap(Self.datedEvent)
        // One file reaches further back than the other; start where both have lines.
        var cutoff = Date.distantPast
        if recentActions.startedMidFile, let first = pastActions.first { cutoff = max(cutoff, first.date) }
        if recentEvents.startedMidFile, let first = pastEvents.first { cutoff = max(cutoff, first.date) }
        var batch = (pastActions + pastEvents).filter { $0.date >= cutoff }
        batch.sort { $0.date < $1.date }
        add(batch)
    }

    /// Reads what the engine wrote since the last call. True when the log changed.
    @discardableResult
    public func poll(now: Date = Date()) -> Bool {
        let before = revision
        var batch = actions.readNew().compactMap { Self.datedAction($0, now: now) }
        batch += events.readNew().compactMap(Self.datedEvent)
        batch.sort { $0.date < $1.date }
        add(batch)
        return revision != before
    }

    /// Empties the window's log. The files are left alone.
    public func clear() {
        entries.removeAll()
        revision += 1
    }

    enum Raw {
        case action(kind: String, fields: [(String, String)])
        case event([String: Any])
    }

    struct Dated {
        var date: Date
        var raw: Raw
    }

    private func add(_ batch: [Dated]) {
        guard !batch.isEmpty else { return }
        for item in batch {
            let line: ActivityLine?
            switch item.raw {
            case let .action(kind, fields): line = ActivityText.describeAction(kind: kind, fields: fields, memory: memory, date: item.date)
            case let .event(object): line = ActivityText.describeEvent(object, memory: &memory, date: item.date)
            }
            guard let line else { continue }
            if let key = line.foldKey, let last = entries.last, last.foldKey == key,
               item.date.timeIntervalSince(last.date) < Self.foldWindow, item.date >= last.date.addingTimeInterval(-1) {
                entries[entries.count - 1].count += 1
                entries[entries.count - 1].date = item.date
                entries[entries.count - 1].detail = line.detail
            } else {
                entries.append(ActivityEntry(id: nextID, date: item.date, category: line.category, title: line.title,
                                             detail: line.detail, count: 1, foldKey: line.foldKey))
                nextID += 1
            }
        }
        if entries.count > limit { entries.removeFirst(entries.count - limit) }
        revision += 1
    }

    private static var utc: Calendar = {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "UTC")!
        return calendar
    }()

    /// The flight recorder writes only the UTC time of day. A line is from the anchor's day unless
    /// that puts it hours after the anchor: then midnight came in between and it is from the day before.
    /// A few seconds or minutes out of order stay on the same day.
    static func date(timeOfDay seconds: Double, near anchor: Date) -> Date {
        let candidate = utc.startOfDay(for: anchor).addingTimeInterval(seconds)
        return candidate.timeIntervalSince(anchor) > 12 * 3600 ? candidate.addingTimeInterval(-86_400) : candidate
    }

    static func datedAction(_ line: String, now: Date) -> Dated? {
        guard let parsed = ActivityText.parseAction(line) else { return nil }
        return Dated(date: date(timeOfDay: parsed.seconds, near: now), raw: .action(kind: parsed.kind, fields: parsed.fields))
    }

    /// Older lines are dated backwards from the file's last write, so a run that went past
    /// midnight keeps its order.
    static func datedActions(_ lines: [String], endingAt end: Date) -> [Dated] {
        var anchor = end
        var dated: [Dated] = []
        for line in lines.reversed() {
            guard let parsed = ActivityText.parseAction(line) else { continue }
            let date = date(timeOfDay: parsed.seconds, near: anchor)
            anchor = date
            dated.append(Dated(date: date, raw: .action(kind: parsed.kind, fields: parsed.fields)))
        }
        return dated.reversed()
    }

    static func datedEvent(_ line: String) -> Dated? {
        ActivityText.parseEvent(line).map { Dated(date: $0.date, raw: .event($0.object)) }
    }
}
