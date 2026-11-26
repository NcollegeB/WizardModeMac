"""Offline tests for Engine/worlds.py: questing past Wizard City and the membership wall.

Run: python3 -m unittest discover -s Tests/EngineTests
"""
import asyncio
import os
import sys
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
sys.path.insert(0, os.path.join(ROOT, "Engine"))
import worlds  # noqa: E402

# Lines as wizsprinter ships them (traversalData/displayZones.txt), the broken ones included.
DISPLAY = """WizardCity;WizardCity/WC_Ravenwood_Teleporter;bartleby
WizardCity;WizardCity/WC_Streets/WC_Unicorn;unicorn way
WizardCity;WizardCity/WC_Shop_Area;shopping district
WizardCity;WizardCity/WC_Streets/WC_OldeTown;olde town
WizardCity;WizardCity/WC_Streets/WC_Triton;triton avenue
Krokopia;Krokotopia/KT_WorldTeleporter;KT world teleporter
Krokotopia;;Krokotopia/KT_Hub;the oasis
Krokotopia;Krokotopia/KT_Pyramid/KT_AltarOfKings;altar of the kings
Krokotopia;Krokotopia/KT_Pyramid/KT_Hall;royal hall
Krokotopia;Krokotopia/KT_Krokosphinx/KT_Arena;grand arena
Marleybone;Marleybone/MB_Hub;regent's square
""".splitlines()

ZONE_MAP = """WORLD - WizardCity
ZONEDOOR;WizardCity/WC_Ravenwood_Teleporter
\tWizardCity/WC_Ravenwood_Teleporter;WizardCity/WC_Ravenwood
\t\tWizardCity/WC_Ravenwood;WizardCity/WC_Hub
END
WORLD - Krokotopia
ZONEDOOR;Krokotopia/KT_WorldTeleporter
\tKrokotopia/KT_WorldTeleporter;Krokotopia/KT_Hub
\t\tKrokotopia/KT_Hub;Krokotopia/KT_Pyramid/KT_AltarOfKings
END
""".splitlines()


class Worlds(unittest.TestCase):
    def test_the_world_is_the_first_part_of_the_zone(self):
        self.assertEqual(worlds.world_of("Krokotopia/KT_Pyramid/KT_Hall"), "Krokotopia")
        self.assertEqual(worlds.world_of(None), "")
        self.assertTrue(worlds.same_world("Krokotopia/KT_Hub", "Krokotopia/Interiors/KT_Shop01"))
        self.assertFalse(worlds.same_world("Krokotopia/KT_Hub", "WizardCity/Interiors/WC_Housing_Dorm_Interior"))
        self.assertFalse(worlds.same_world(None, None), "nothing read yet is no world")

    def test_any_world_prefix_comes_off_the_zone_name(self):
        self.assertEqual(worlds.zone_stem("WizardCity/WC_Streets/WC_Triton"), "Triton")
        self.assertEqual(worlds.zone_stem("Krokotopia/KT_Pyramid/KT_AltarOfKings"), "AltarOfKings")
        self.assertEqual(worlds.zone_stem("Wysteria/PA_Hub"), "Hub")


class DisplayNames(unittest.TestCase):
    def setUp(self):
        self.entries = worlds.parse_display_zones(DISPLAY)

    def test_the_broken_lines_are_read_right(self):
        self.assertIn(("Krokotopia", "Krokotopia/KT_Hub", "the oasis"), self.entries)
        self.assertIn(("Krokotopia", "Krokotopia/KT_WorldTeleporter", "KT world teleporter"), self.entries)

    def test_a_quest_place_is_found_in_the_world_he_is_in(self):
        self.assertEqual(worlds.zone_for_place(self.entries, "Krokotopia", "The Oasis"), "Krokotopia/KT_Hub")
        self.assertEqual(worlds.zone_for_place(self.entries, "Krokotopia", "Oasis"), "Krokotopia/KT_Hub")
        self.assertEqual(worlds.zone_for_place(self.entries, "Krokotopia", "Altar of the Kings"),
                         "Krokotopia/KT_Pyramid/KT_AltarOfKings")
        self.assertEqual(worlds.zone_for_place(self.entries, "WizardCity", "Triton Avenue"), "WizardCity/WC_Streets/WC_Triton")
        self.assertEqual(worlds.zone_for_place(self.entries, "WizardCity", "Olde Town"), "WizardCity/WC_Streets/WC_OldeTown")

    def test_never_a_zone_of_another_world(self):
        # The navigator would walk to the Spiral door for one, and use it.
        self.assertIsNone(worlds.zone_for_place(self.entries, "Krokotopia", "Triton Avenue"))
        self.assertIsNone(worlds.zone_for_place(self.entries, "WizardCity", "The Oasis"))
        self.assertIsNone(worlds.zone_for_place(self.entries, "Krokotopia", ""))

    def test_the_same_name_beats_a_longer_one(self):
        entries = worlds.parse_display_zones(["Krokotopia;Krokotopia/KT_Hub_Sphinx;krokosphinx",
                                              "Krokotopia;Krokotopia/KT_Krokosphinx/KT_Arena;krokosphinx arena"])
        self.assertEqual(worlds.zone_for_place(entries, "Krokotopia", "Krokosphinx"), "Krokotopia/KT_Hub_Sphinx")
        self.assertEqual(worlds.zone_for_place(entries, "Krokotopia", "Krokosphinx Arena"), "Krokotopia/KT_Krokosphinx/KT_Arena")

    def test_the_objective_names_the_zone_he_stands_in(self):
        self.assertTrue(worlds.zone_named_in("WizardCity/WC_Streets/WC_Triton", "Collect Cog in Triton Avenue (0 of 3)"))
        self.assertTrue(worlds.zone_named_in("Krokotopia/KT_Hub", "Talk to Sergeant Major Talbot in The Oasis", self.entries))
        self.assertTrue(worlds.zone_named_in("Krokotopia/KT_Pyramid/KT_AltarOfKings", "Defeat Krokopatra in Altar of the Kings",
                                             self.entries))
        self.assertFalse(worlds.zone_named_in("Krokotopia/KT_Hub", "Talk to Sergeant Major Talbot in The Oasis"),
                         "without its display name KT_Hub is just \"hub\"")
        self.assertFalse(worlds.zone_named_in("WizardCity/WC_Streets/WC_Unicorn", "Collect Cog in Triton Avenue", self.entries))

    def test_a_building_of_the_street_counts_unless_asked_not_to(self):
        zone = "WizardCity/WC_Streets/Interiors/WC_OldeTown_T2"
        self.assertTrue(worlds.zone_named_in(zone, "Defeat Foulgaze in Olde Town"))
        self.assertFalse(worlds.zone_named_in(zone, "Collect Mushroom in Olde Town", numbered_parts=False))
        self.assertTrue(worlds.zone_named_in("WizardCity/WC_Streets/WC_OldeTown", "Collect Mushroom in Olde Town",
                                             numbered_parts=False))

    def test_the_navigators_map_per_world(self):
        self.assertEqual(worlds.travel_zones(ZONE_MAP, "Krokotopia"),
                         {"Krokotopia/KT_WorldTeleporter", "Krokotopia/KT_Hub", "Krokotopia/KT_Pyramid/KT_AltarOfKings"})
        self.assertIn("WizardCity/WC_Hub", worlds.travel_zones(ZONE_MAP, "WizardCity"))
        self.assertEqual(worlds.travel_zones(ZONE_MAP, ""), set())


class WorldOrder(unittest.TestCase):
    # Root.wad's own strings, as read on 2026-11-26 (OrderedWorlds.lang, WorldNames.lang).
    ORDERED = {"World_1": "Wizard City", "World_10": "Avalon", "World_2": "Krokotopia", "World_3": "Marleybone",
               "World_4": "Mooshu", "World_5": "Dragonspyre", "World_6": "Grizzleheim"}
    NAMES = {"WizardCity": "Wizard City", "Krokotopia": "Krokotopia", "Marleybone": "Marleybone", "MooShu": "MooShu",
             "DragonSpire": "Dragonspyre", "Grizzleheim": "Grizzleheim", "Avalon": "Avalon", "Crafting": "Crafting",
             "G14_DM": "Castle Darkmoor"}

    def test_story_order_and_zone_keys(self):
        self.assertEqual(worlds.ordered_worlds(self.ORDERED, self.NAMES)[:5],
                         [("WizardCity", "Wizard City"), ("Krokotopia", "Krokotopia"), ("Marleybone", "Marleybone"),
                          ("MooShu", "MooShu"), ("DragonSpire", "Dragonspyre")])
        self.assertEqual(worlds.ordered_worlds(self.ORDERED, self.NAMES)[-1], ("Avalon", "Avalon"))   # World_10 after World_6

    def test_only_keys_that_zones_start_with(self):
        got = worlds.ordered_worlds(self.ORDERED, self.NAMES, zone_prefixes={"WizardCity", "Krokotopia"})
        self.assertEqual([key for key, _ in got], ["WizardCity", "Krokotopia"])

    def test_spiral_doors(self):
        lines = ["WORLD - WizardCity", "ZONEDOOR;100;100;100;WizardCity/WC_Ravenwood_Teleporter",
                 "NPC;1;2;3;WizardCity/WC_Hub", "ZONEDOOR;9.9;-81.2;134.3;Krokotopia/KT_WorldTeleporter"]
        self.assertEqual(worlds.spiral_door_zones(lines), {"WizardCity": "WizardCity/WC_Ravenwood_Teleporter",
                                                           "Krokotopia": "Krokotopia/KT_WorldTeleporter"})
        self.assertEqual(worlds.spiral_door_spot(lines, "Krokotopia"), (9.9, -81.2, 134.3, "Krokotopia/KT_WorldTeleporter"))
        self.assertIsNone(worlds.spiral_door_spot(lines, "MooShu"))


def _navigator_data():
    for base in (os.environ.get("DEIMOS_SRC"), os.path.join(ROOT, ".build", "deimos-src"),
                 os.path.join(ROOT, "..", "WizardModeMac", ".build", "deimos-src")):
        if base:
            path = os.path.join(base, "libs", "wizsprinter", "wizwalker", "extensions", "wizsprinter", "traversalData")
            if os.path.isdir(path):
                return path
    return None


@unittest.skipUnless(_navigator_data(), "pinned upstream sources not found (.build/deimos-src or DEIMOS_SRC)")
class TheShippedNavigatorData(unittest.TestCase):
    def lines(self, name):
        with open(os.path.join(_navigator_data(), name), encoding="utf-8", errors="replace") as f:
            return f.readlines()

    def test_the_oasis_and_every_wizard_city_place_resolve(self):
        entries = worlds.parse_display_zones(self.lines("displayZones.txt"))
        self.assertEqual(worlds.zone_for_place(entries, "Krokotopia", "The Oasis"), "Krokotopia/KT_Hub")
        # Wizard City lookups land where wizsprinter's own "WC <place>" lookup landed before.
        for world, zone, name in entries:
            if world == "WizardCity":
                self.assertEqual(worlds.zone_for_place(entries, "WizardCity", name), zone, name)

    def test_the_lookup_never_leaves_the_world(self):
        entries = worlds.parse_display_zones(self.lines("displayZones.txt"))
        for world, _zone, name in entries:
            found = worlds.zone_for_place(entries, world, name)
            self.assertEqual(worlds.world_of(found), world, name)

    def test_every_first_arc_world_has_a_spiral_door(self):
        doors = worlds.spiral_door_zones(self.lines("uniqueObjectLocations.txt"))
        for key in ("WizardCity", "Krokotopia", "Marleybone", "MooShu", "DragonSpire"):
            self.assertTrue(doors.get(key, "").startswith(key + "/"), key)

    def test_the_map_knows_krokotopia(self):
        zones = worlds.travel_zones(self.lines("zoneMap.txt"), "Krokotopia")
        self.assertIn("Krokotopia/KT_Hub", zones)
        self.assertIn("Krokotopia/KT_WorldTeleporter", zones)
        self.assertFalse(any(not zone.startswith("Krokotopia/") for zone in zones))


# --- membership walls ---------------------------------------------------------------

class Window:
    def __init__(self, name, text="", children=(), visible=True):
        self._name, self._text, self._children, self.visible = name, text, list(children), visible

    async def name(self):
        return self._name

    async def maybe_text(self):
        return self._text

    async def children(self):
        return self._children

    async def is_visible(self):
        return self.visible


WALL_TEXT = "<center>To play in the Pyramid of the Sun you will need to either Pay by Zone OR upgrade to a Membership!</center>"


def two_slot_offer(zone_text=WALL_TEXT, visible=True):
    """GUI/AccessPass2Slots.gui as the game builds it: no name of its own, then subscribeBG."""
    no_thanks = Window("btnNoThanks")
    panel = Window("", visible=visible, children=[Window("subscribeBG", children=[
        Window("TitleText", "<center>Premium Zone"),
        Window("lblOr", "<center>OR"),
        Window("exitButtons", children=[Window("btnBuyCrowns", "Buy Crowns"), no_thanks]),
        Window("TextArea", children=[Window("zoneText", zone_text)]),
        Window("PurchaseSection", children=[Window("btnAccessPass"), Window("accessPassExplanation",
                                            "<center>750 Crowns unlocks these premium areas for all characters on this account, forever!")]),
        Window("SubscribeSection", children=[Window("btnSubscribe"), Window("subscribeDescription",
                                             "<center>Become a member for unlimited access to all Wizard101 areas!")]),
    ])])
    root = Window("root", children=[Window("WorldView", children=[Window("windowHUD"), panel])])
    return root, no_thanks


def find(root):
    return asyncio.run(worlds.find_wall(root))


class Walls(unittest.TestCase):
    def test_the_games_wall_is_found_and_only_no_thanks_is_offered(self):
        root, no_thanks = two_slot_offer()
        wall = find(root)
        self.assertTrue(wall["area"])
        self.assertIs(wall["decline"], no_thanks)
        self.assertEqual(wall["decline_name"], "btnNoThanks")
        self.assertIn("btnAccessPass", wall["buttons"])
        self.assertEqual(worlds.wall_place(" ".join(wall["texts"])), "the Pyramid of the Sun")

    def test_an_area_offer_counts_even_when_its_text_is_unreadable(self):
        root, _ = two_slot_offer(zone_text="")
        self.assertTrue(find(root)["area"], "Pay by Zone (btnAccessPass) is only offered for an area")

    def test_nothing_on_screen(self):
        self.assertIsNone(find(Window("root", children=[Window("WorldView", children=[Window("windowHUD")])])))
        root, _ = two_slot_offer(visible=False)
        self.assertIsNone(find(root), "a closed window the game keeps around is not a wall")

    def test_the_hud_is_not_walked(self):
        # Its timed access pass corner (HUDWindow.gui containerForTimedAccessPasses) is no wall,
        # and it is the biggest tree on screen.
        hud = Window("windowHUD", children=[Window("subscribeBG", children=[Window("btnAccessPass")])])
        self.assertIsNone(find(Window("root", children=[Window("WorldView", children=[hud])])))

    def test_confirm_boxes_that_borrow_the_name_are_left_alone(self):
        # ConfirmWithWordWindow.gui and ConfirmWith3DView.gui call their box buyAccessPassWindow too.
        confirm = Window("buyAccessPassWindow", children=[Window("messageBoxBG", children=[
            Window("txtQuestion", "Type DELETE to delete this item"), Window("btnDelete"), Window("btnCancel")])])
        self.assertIsNone(find(Window("root", children=[confirm])))

    def test_the_crowns_purchase_box_counts(self):
        buy = Window("buyAccessPassWindow", children=[Window("messageBoxBG", children=[
            Window("AccessPassWindow", children=[Window("Cost", "750")]), Window("btnBuy"), Window("btnCancel")])])
        wall = find(Window("root", children=[buy]))
        self.assertTrue(wall["area"])
        self.assertEqual(wall["decline_name"], "btnCancel")

    def test_another_upsell_is_closed_but_is_no_wall(self):
        energy = Window("PayToPlay", children=[Window("subscribeBG", children=[
            Window("wndEnergyFrame", children=[Window("lblEnergy", "Energy")]),
            Window("exitButtons", children=[Window("btnNoThanks")]), Window("btnSubscribe")])])
        wall = find(Window("root", children=[energy]))
        self.assertFalse(wall["area"])
        self.assertEqual(wall["decline_name"], "btnNoThanks")

    def test_no_button_that_buys_is_ever_offered(self):
        offer = Window("AccessPassOffer", children=[Window("subscribeBG", children=[
            Window("btnAccessPass"), Window("btnBuyCrowns"), Window("btnSubscribe"), Window("btnRentAccessPass"),
            Window("btnPayByMobile")])])
        wall = find(Window("root", children=[offer]))
        self.assertTrue(wall["area"])
        self.assertIsNone(wall["decline"])


class WallWords(unittest.TestCase):
    def test_the_games_own_words(self):
        self.assertTrue(worlds.is_wall_text(WALL_TEXT))
        self.assertTrue(worlds.is_wall_text("Sorry, young Wizard. This area is only available to subscribers or access pass holders!"))
        self.assertTrue(worlds.is_wall_text("<center><font=WizardNormal>This zone is for subscribers only."))
        self.assertTrue(worlds.is_wall_text("<center><string;GUI_AccessPassZonesCenter></center>"), "a tag not filled in yet")

    def test_ordinary_boxes_are_not_walls(self):
        for text in ("Someone wants to be your friend.", "Unable to find your zone on server (connect too long?)",
                     "Collect Cog in Triton Avenue (0 of 3)", "Are you sure you want to flee?",
                     "Become a member for unlimited access to all Wizard101 areas!"):
            self.assertFalse(worlds.is_wall_text(text), text)

    def test_a_message_box_wall_is_closed_with_no_thanks_or_cancel_only(self):
        self.assertEqual(worlds.decline_label(["Upgrade", "Pay by Zone", "No Thanks"]), 2)
        self.assertEqual(worlds.decline_label(["Buy", "Cancel"]), 1)
        self.assertIsNone(worlds.decline_label(["Yes", "Become a Member"]))
        self.assertEqual(worlds.decline_label(["OK"]), 0)
        self.assertIsNone(worlds.decline_label(["OK", "Buy Crowns"]), "an OK next to a purchase is not pressed")


def _game_data():
    import gear_data
    return gear_data.find_game_data()


def _lang(root, name):
    lines = root.read(f"Locale/en-US/{name}.lang").decode("utf-16").replace("\r\n", "\n").split("\n")
    return {lines[i].strip(): lines[i + 2] for i in range(1, len(lines) - 2, 3)}


@unittest.skipUnless(_game_data(), "the game is not installed on this machine")
class TheInstalledGame(unittest.TestCase):
    def test_the_wall_windows_are_the_games_own(self):
        import gear_data
        shared = gear_data.Wad(os.path.join(_game_data(), "_Shared-WorldData.wad"))
        try:
            layout = {name: shared.read(f"GUI/{name}.gui").decode("utf-8", "replace")
                      for name in ("AccessPass2Slots", "AccessPass3Slots", "PayToPlay", "AccessPassOffer")}
        finally:
            shared.close()
        for name, text in layout.items():
            self.assertIn("<m_sName>subscribeBG</m_sName>", text, name)
            self.assertIn("<m_sName>btnNoThanks</m_sName>", text, name)
            self.assertIn("<m_sName>btnAccessPass</m_sName>", text, name)

    def test_the_world_order_is_the_games_own(self):
        import gear_data
        root = gear_data.Wad(os.path.join(_game_data(), "Root.wad"))
        try:
            ordered, names = _lang(root, "OrderedWorlds"), _lang(root, "WorldNames")
        finally:
            root.close()
        # (A world's zone files arrive only once it is visited, so they cannot tell which keys are real.)
        got = worlds.ordered_worlds(ordered, names)
        self.assertEqual([key for key, _ in got[:5]], ["WizardCity", "Krokotopia", "Marleybone", "MooShu", "DragonSpire"])

    def test_the_wall_text_is_the_games_own(self):
        import gear_data
        root = gear_data.Wad(os.path.join(_game_data(), "Root.wad"))
        try:
            gui = _lang(root, "GUI")
            free = root.read("AccessPass.xml").decode("utf-8-sig", "replace")
        finally:
            root.close()
        self.assertTrue(worlds.is_wall_text(gui["AccessPassZones"].replace("#1:$ZONES$", "the Pyramid of the Sun")))
        self.assertTrue(worlds.is_wall_text(gui["PayToPlay"]))
        # The Oasis is free to play and the Pyramid of the Sun is not: the first wall in Krokotopia.
        free_to_play = free.split('<AccessPass Key="FreeToPlay"', 1)[1].split("</AccessPass>", 1)[0]
        self.assertIn("<Zone>Krokotopia/KT_Hub</Zone>", free_to_play)
        self.assertNotIn("<Zone>Krokotopia/KT_Pyramid/KT_AltarOfKings</Zone>", free_to_play)


if __name__ == "__main__":
    unittest.main()
