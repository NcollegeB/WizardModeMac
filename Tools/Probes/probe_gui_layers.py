"""Where the game's own layout files define a window, and how each top window is styled. Reads
the game's .wad files only: it never attaches to the game and changes nothing.

For the window policy (Engine/window_policy.py): the live check on 2026-11-26 recorded
WorldView/BallonLayer and WorldView/WizardPatchingWindow as unknown windows on every run. They
look like parts of the screen, not pop-ups. This prints what the game's data says about them, so
the policy can tell the screen's layers from pop-ups by that data instead of by a list of names:

  1. every layout (GUI/*.gui in any wad) that names each window asked for, with the window's
     class, style and flags and where it sits in the layout;
  2. how often each style word appears on the top window of a layout;
  3. the top windows whose style lets the mouse through, and the style of the message box and
     of the other windows the policy already answers, to compare.

usage: python3 Tools/Probes/probe_gui_layers.py [GameData folder] [window name ...]

A layout's label and tooltip (m_sLabel, m_sTip, often a langcode key) are printed when it has
them, so a control can be told by what it says: `... Pet` lists the pet controls, to find the
HUD's way to play as the pet.
"""
import collections
import glob
import os
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Engine"))
import gear_data  # noqa: E402

ASKED = ("BallonLayer", "WizardPatchingWindow")
# Windows the policy already has a rule for, printed for comparison.
COMPARE = ("MessageBoxModalWindow", "shopGUI", "windowHUD", "wndDialogMain", "PayToPlay", "AccessPassOffer")


UNREADABLE = []


def own(element, tag) -> str:
    found = element.find(tag)
    return (found.text or "").strip() if found is not None else ""


def walk(element, path=()):
    name = own(element, "m_sName")
    here = path + (name,)
    yield element, here
    children = element.find("m_Children")
    if children is not None:
        for child in children.findall("Class"):
            yield from walk(child, here)


def layouts(folder):
    """(wad, file, top Class element) for every GUI layout the game ships."""
    for wad_path in sorted(glob.glob(os.path.join(folder, "*.wad"))):
        try:
            wad = gear_data.Wad(wad_path)
        except Exception as error:  # noqa: BLE001
            print(f"  (cannot open {os.path.basename(wad_path)}: {error})")
            continue
        try:
            for file in sorted(wad.files):
                if not file.lower().endswith(".gui"):
                    continue
                try:
                    root = ET.fromstring(wad.read(file).decode("utf-8-sig", "replace"))
                except Exception as error:  # noqa: BLE001
                    UNREADABLE.append(f"{os.path.basename(wad_path)}:{file}: {error}")
                    continue
                top = root if root.tag == "Class" else root.find("Class")
                if top is not None:
                    yield os.path.basename(wad_path), file, top
        finally:
            wad.close()


def describe(element):
    words = "".join(f" {tag[3:].lower()}={own(element, tag)!r}" for tag in ("m_sLabel", "m_sTip") if own(element, tag))
    return f"class={element.get('Name')!r} style={own(element, 'm_Style')!r} flags={own(element, 'm_Flags')!r}{words}"


def main():
    args = sys.argv[1:]
    folder = gear_data.find_game_data(args[0] if args and os.path.isdir(args[0]) else None)
    asked = tuple(a for a in args if not os.path.isdir(a)) or ASKED
    if not folder:
        sys.exit("No GameData folder with Root.wad found (pass it as the first argument).")
    print("GameData:", folder)
    styles, letting_through, compare, found, count = collections.Counter(), [], {}, [], 0
    for wad, file, top in layouts(folder):
        count += 1
        top_name = own(top, "m_sName")
        words = [w.strip() for w in own(top, "m_Style").split("|") if w.strip()]
        styles.update(words)
        if any("CAPTURE_MOUSE" in w or "TRANSPARENT" in w for w in words):
            letting_through.append(f"{top_name or '(no name)'}  [{wad}:{file}]  {own(top, 'm_Style')}")
        for element, path in walk(top):
            name = path[-1]
            if any(a.lower() in name.lower() for a in asked) or any(a.lower() in file.lower() for a in asked):
                found.append(f"{wad}:{file}\n    {' / '.join(p or '(no name)' for p in path)}\n    {describe(element)}")
            if name in COMPARE and name not in compare:
                compare[name] = f"{wad}:{file} ({'top' if len(path) == 1 else 'inside ' + path[0]}) {describe(element)}"
    print(f"\n{count} layouts read, {len(UNREADABLE)} not readable as XML" + (":" if UNREADABLE else "."))
    print("\n".join("  " + line for line in UNREADABLE[:5]))
    print(f"\n1. Layouts naming {', '.join(asked)}:")
    print("\n".join("  " + line for line in found) or "  none: the client builds them itself, not from a layout file")
    print("\n2. Style words on top windows:")
    for word, n in styles.most_common():
        print(f"  {n:5}  {word}")
    print(f"\n3. Top windows whose style lets the mouse through ({len(letting_through)}):")
    print("\n".join("  " + line for line in letting_through[:120]))
    print("\n   Windows the policy already answers:")
    print("\n".join(f"  {name}: {compare.get(name, 'not in any layout')}" for name in COMPARE))


if __name__ == "__main__":
    main()
