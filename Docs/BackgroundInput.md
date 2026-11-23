# Background input capability

The shipped input layer performs only `AXPress` on an exposed, enabled `AXButton` in the verified Wizard101 window. It matches the Accessibility window by PID, exact title and frame, requires a unique exact label at the observed OCR bounds, and checks the window and control again immediately before the action. Window chrome is excluded. Missing Accessibility permission, an unsupported custom-rendered surface, ambiguous targets and stale observations are refused.

An Accessibility success reports delivery of an action request. The caller must observe the game again to establish what happened. Errors are never automatically retried: Apple documents that a timeout may occur even when an action took place. The input layer never activates an app, restores focus, moves the physical pointer or sends a global event. A detected focus or pointer change during the target's response stops the action sequence; it is not undone.

## Local native scratch experiment

On this Mac, a separate temporary AppKit window was opened behind the currently frontmost application. Both Accessibility and event-posting permissions were already allowed. Only the temporary child process created by the probe was addressed.

- `AXUIElementPerformAction(..., AXPress)` returned success and triggered exactly one native button action.
- The frontmost PID remained unchanged, and the pointer's exact coordinates remained unchanged.
- A standard `NSEvent.mouseEvent(... windowNumber: ...)`, converted to `CGEvent` and posted to that child PID, triggered zero `mouseDown` events and no additional button action.

The second route is therefore **not included** in the production input layer. This single scratch experiment does not prove that every application rejects addressed events; it establishes no working coordinate-input route for this project. No game or unrelated application received input.

The evidence is in [BackgroundInputProbe-result.json](BackgroundInputProbe-result.json). The reproducible source is [BackgroundInputProbe.swift](../Tools/BackgroundInputProbe.swift). It creates its own scratch window, performs one AX press and at most one documented addressed mouse down/up pair if the OS permits them, records focus/pointer state, and terminates its child. It does not request permission or use private event fields.

```sh
mkdir -p /tmp/wizardmode-input-proof
swiftc -swift-version 5 Tools/BackgroundInputProbe.swift -o /tmp/wizardmode-input-proof/probe
/tmp/wizardmode-input-proof/probe /tmp/wizardmode-input-proof
```

Wizard101 compatibility must be established separately through a read-only Accessibility inspection of its verified game window. A successful native scratch button test does not imply that rendered spell cards, dialogue buttons or combat targets expose accessible actions. Unsupported controls remain unavailable; there is no fallback to foreground input or global clicks.

## Apple documentation

- [AXUIElementPerformAction](https://developer.apple.com/documentation/applicationservices/1462091-axuielementperformaction): addressed action request and error semantics.
- [Accessibility actions](https://developer.apple.com/documentation/applicationservices/carbon_accessibility/actions): `AXPress` and other defined actions.
- [AXUIElementCreateApplication](https://developer.apple.com/documentation/applicationservices/1459374-axuielementcreateapplication): PID-scoped Accessibility application object.
- [CGEvent.postToPid](https://developer.apple.com/documentation/coregraphics/cgevent/posttopid(_:)): the documented process-targeted event API evaluated only in the scratch test.
