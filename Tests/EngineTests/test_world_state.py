"""Offline tests for Engine/world_state.py with a stand-in window tree.

Run: python3 -m unittest discover -s Tests/EngineTests
"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Engine"))
import world_state  # noqa: E402


class Window:
    def __init__(self, name, visible=True, children=()):
        self._name, self.visible, self._children = name, visible, list(children)

    async def name(self):
        return self._name

    async def is_visible(self):
        return self.visible

    async def children(self):
        return self._children

    async def flags(self):
        return 1 if self.visible else 0

    async def target_alpha(self):
        return 1.0


class Client:
    """WorldView with the HUD up, nothing else on screen."""

    def __init__(self):
        self.battle = False
        self.hud = Window("windowHUD")
        self.dialogue = Window("wndDialogMain", visible=False)
        self.world = Window("WorldView", children=[self.hud, self.dialogue, Window("WizardChatBox")])
        self.root_window = Window("root", children=[self.world])

    async def in_battle(self):
        return self.battle


class BusyReason(unittest.IsolatedAsyncioTestCase):
    async def test_idle_in_the_world(self):
        self.assertIsNone(await world_state.busy_reason(Client()))

    async def test_a_hidden_hud_is_a_scene(self):
        client = Client()
        client.hud.visible = False
        self.assertEqual(await world_state.busy_reason(client), "cinematic")

    async def test_the_dialogue_box(self):
        client = Client()
        client.dialogue.visible = True
        client.hud.visible = False
        self.assertEqual(await world_state.busy_reason(client), "dialogue")

    async def test_a_hidden_dialogue_box_left_in_the_tree_is_not_dialogue(self):
        client = Client()
        self.assertIsNone(await world_state.busy_reason(client))

    async def test_loading_duel_and_popups(self):
        client = Client()
        client.world._children.append(Window("TransitionWindow"))
        self.assertEqual(await world_state.busy_reason(client), "loading")
        client = Client()
        client.root_window._children.append(Window("MessageBoxModalWindow"))
        self.assertEqual(await world_state.busy_reason(client), "popup MessageBoxModalWindow")
        client = Client()
        client.root_window._children.append(Window("MessageBoxModalWindow", visible=False))
        self.assertIsNone(await world_state.busy_reason(client))
        client = Client()
        client.world._children.append(Window("NewSpellbookLayoutWarningWindow"))
        self.assertEqual(await world_state.busy_reason(client), "popup NewSpellbookLayoutWarningWindow")
        client = Client()
        client.battle = True
        self.assertEqual(await world_state.busy_reason(client), "duel")

    async def test_no_world_view(self):
        client = Client()
        client.root_window._children = []
        self.assertEqual(await world_state.busy_reason(client), "no world view")


class Waiting(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.trail = []
        world_state.configure(trail=lambda kind, **data: self.trail.append((kind, data)))
        world_state._seen.update(reason="not sampled", busy_at=time.time(), sampled_at=0.0, since=time.time())

    async def test_settled_needs_a_quiet_stretch(self):
        client = Client()
        self.assertFalse(await world_state.settled(client, quiet=5))  # just started: not quiet long enough
        world_state._seen["busy_at"] = time.time() - 6
        self.assertTrue(await world_state.settled(client, quiet=5))
        client.hud.visible = False
        self.assertFalse(await world_state.settled(client, quiet=5))
        client.hud.visible = True
        self.assertFalse(await world_state.settled(client, quiet=5), "the scene only just ended")

    async def test_changes_are_recorded(self):
        client = Client()
        await world_state.sample(client)
        client.hud.visible = False
        await world_state.sample(client)
        kinds = [(kind, data["reason"]) for kind, data in self.trail]
        self.assertEqual(kinds, [("world_idle", None), ("world_busy", "cinematic")])

    async def test_a_teleport_waits_for_the_scene_to_end(self):
        client = Client()
        client.hud.visible = False
        started = time.time()
        self.assertEqual(await world_state.wait_out_scene(client, quiet=0.2, timeout=0.6), "cinematic")
        self.assertGreaterEqual(time.time() - started, 0.6)
        client.hud.visible = True
        started = time.time()
        self.assertIsNone(await world_state.wait_out_scene(client, quiet=0.2, timeout=2))
        self.assertLess(time.time() - started, 0.5, "only the quiet stretch after the last scene sample")

    async def test_a_teleport_does_not_wait_for_a_duel_or_loading(self):
        client = Client()
        client.battle = True
        started = time.time()
        self.assertIsNone(await world_state.wait_out_scene(client, quiet=0.2, timeout=2))
        self.assertLess(time.time() - started, 0.2)


if __name__ == "__main__":
    unittest.main()
