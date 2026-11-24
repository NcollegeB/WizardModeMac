"""The deck page on client builds newer than the pinned wizwalker.

The pinned DeckBuilder is used unchanged. What moved in the game client is patched here,
in the same way mac_adapter.py does it for the rest of the engine, and only when the
running client really has the newer layout.

Found by reading the live client (build r814545, 2026-11-24):

1. The list of known spells is no longer one window called "SpellList". There are two,
   "AllPageSpellList" and "SchoolPageSpellList", and the one for the chosen school tab is
   visible. DeckBuilder asks for "SpellList" and gets the visible one.
2. A list control keeps its entries 0x80 bytes further on (+0x300 instead of +0x280), and
   with them the fields after it (page start index, card sizes).
3. A spell-list entry is 0x78 bytes instead of 0xA8. The spell, "copies allowed" and
   "copies in the deck" are where they were (+0x00, +0x10, +0x14); "can be added" moved
   from +0xA0 to +0x70.
4. wizwalker reads a list from its first entry to the end of the memory reserved for it,
   which for the deck is more than the cards in it, and then counts the real cards by
   hovering over the deck's slots. The end of the used part is stored right there, so on
   the newer layout the cards are counted from that and nothing is hovered.

The layout is detected from the data: it is the one whose first spell entry points at a
real spell. Until a layout has been detected nothing can be written through these
classes, so a start index is never written to a guessed place.
"""
from __future__ import annotations

LAYOUTS = (
    {"name": "pinned wizwalker", "shift": 0x00, "spell_entry": 0xA8, "enabled": 0xA0, "exact_end": False},
    {"name": "r814545", "shift": 0x80, "spell_entry": 0x78, "enabled": 0x70, "exact_end": True},
)
ENTRIES = 0x280       # plus the layout's shift, like the three below
START_INDEX = 0x308
SPELL_CARD_SIZE = (0x30C, 0x310)
DECK_CARD_FIELDS = (0x2A4, 0x2A8, 0x2AC, 0x2B0)
DECK_ENTRY = 0x28
SPELL_LIST_NAMES = ("AllPageSpellList", "SchoolPageSpellList")
MOST_ENTRIES = 600

state = {"layout": None, "installed": False}


class UnknownLayout(RuntimeError):
    """The deck page of this client build is not one this adapter knows."""


def entry_addresses(begin: int, end: int, size: int) -> list:
    """Addresses of the entries in a vector, or [] if the pointers make no sense."""
    if not (0 < begin <= end) or (end - begin) % size or (end - begin) // size > MOST_ENTRIES:
        return []
    return list(range(begin, end, size))


async def choose_layout(first_entry_shows_a_spell):
    """The first layout for which `await first_entry_shows_a_spell(layout)` is true, else None."""
    for layout in LAYOUTS:
        try:
            if await first_entry_shows_a_spell(layout):
                return layout
        except Exception:
            continue
    return None


def install():
    """Patch the pinned classes. Safe to call more than once."""
    if state["installed"]:
        return
    from wizwalker.extensions.scripting import deck_builder as builder_module
    from wizwalker.memory.memory_object import Primitive
    from wizwalker.memory.memory_objects import window as windows

    SpellList, DeckList = windows.SpellListControl, windows.DeckListControl
    SpellEntry, DeckEntry = windows.SpellListControlSpellEntry, windows.DeckListControlSpellEntry
    Builder = builder_module.DeckBuilder
    upstream_named_window = builder_module._maybe_get_named_window
    upstream_deck_count = Builder.get_deck_count
    upstream_item_count = Builder.get_item_card_count

    async def vector(control, layout, size, kind, exact_end):
        offset = ENTRIES + layout["shift"]
        begin = await control.read_value_from_offset(offset, Primitive.uint64)
        end = await control.read_value_from_offset(offset + (8 if exact_end else 16), Primitive.uint64)
        return [kind(control.hook_handler, address) for address in entry_addresses(begin, end, size)]

    async def layout_of(spell_list):
        """Detect once, from a spell list that has spells in it."""
        if state["layout"] is None:
            async def shows_a_spell(layout):
                entries = await vector(spell_list, layout, layout["spell_entry"], SpellEntry, layout["exact_end"])
                spell = await entries[0].graphical_spell() if entries else None
                template = await spell.spell_template() if spell else None
                name = await template.name() if template else ""
                return bool(name) and len(name) < 80 and name.isprintable()
            state["layout"] = await choose_layout(shows_a_spell)
        if state["layout"] is None:
            raise UnknownLayout("the deck page's spell list is not laid out in a way this adapter knows")
        return state["layout"]

    def known_layout():
        if state["layout"] is None:
            raise UnknownLayout("the deck page layout has not been detected yet")
        return state["layout"]

    async def spell_entries(self):
        layout = await layout_of(self)
        return await vector(self, layout, layout["spell_entry"], SpellEntry, layout["exact_end"])

    async def deck_entries(self):
        layout = known_layout()
        return await vector(self, layout, DECK_ENTRY, DeckEntry, layout["exact_end"])

    async def start_index(self):
        return await self.read_value_from_offset(START_INDEX + known_layout()["shift"], Primitive.uint32)

    async def write_start_index(self, value):
        # DeckBuilder sets the page before every click, nearly always to the page already
        # showing. Nothing is written then, so the client's memory is touched as little as possible.
        if await start_index(self) != value:
            await self.write_value_to_offset(START_INDEX + known_layout()["shift"], value, Primitive.uint32)

    def shifted(offset):
        async def read(self):
            return await self.read_value_from_offset(offset + known_layout()["shift"], Primitive.uint32)
        return read

    async def enabled(self):
        return bool(await self.read_value_from_offset(known_layout()["enabled"], Primitive.uint8))

    SpellList.spell_entries = spell_entries
    SpellList.start_index = start_index
    SpellList.write_start_index = write_start_index
    SpellList.card_size_horizontal, SpellList.card_size_vertical = (shifted(offset) for offset in SPELL_CARD_SIZE)
    DeckList.spell_entries = deck_entries
    (DeckList.card_size_horizontal, DeckList.card_size_vertical, DeckList.card_spacing,
     DeckList.card_spacing_vertical_adjust) = (shifted(offset) for offset in DECK_CARD_FIELDS)
    SpellEntry.enabled = enabled

    async def named_window(parent, name, retries=4):
        if name == "SpellList":
            shown = []
            for candidate in SPELL_LIST_NAMES:
                for window in await parent.get_windows_with_name(candidate):
                    if await window.is_visible():
                        shown.append(window)
            if len(shown) == 1:
                return shown[0]
        return await upstream_named_window(parent, name, retries)

    builder_module._maybe_get_named_window = named_window

    async def count_cards(self, window_name, upstream):
        """With the exact end of the list known, the cards are counted and nothing is hovered."""
        layout = state["layout"]
        if layout is None or not layout["exact_end"]:
            return await upstream(self)
        window = await named_window(self.client.root_window, window_name)
        control = windows.DynamicDeckListControl(self.client.hook_handler, await window.read_base_address())
        return len(await control.spell_entries())

    async def get_deck_count(self):
        return await count_cards(self, "CardsInDeck", upstream_deck_count)

    async def get_item_card_count(self):
        return await count_cards(self, "ItemSpells", upstream_item_count)

    Builder.get_deck_count = get_deck_count
    Builder.get_item_card_count = get_item_card_count
    state["installed"] = True
