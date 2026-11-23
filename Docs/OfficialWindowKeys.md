# Fixed background keys through the official runtime

The native Swift app can address ordinary keyboard window messages through the compatibility runtime already included inside the signed official Wizard101 Mac app. A separately installed CrossOver app is not used. The helper is compiled from the small C source in `Tools/OfficialWindowKeys/` and packaged as `OfficialWindowKeys.exe` (10 KB) in the app's Resources directory. SwiftPM tests and CLI builds use the same resource through `Bundle.module`.

The backend contains no physical mouse movement, global/hardware key injection, activation/focus changes, arbitrary text, game-memory access, binary patching, or code installation into another process. It uses only documented window metadata, a process handle with `PROCESS_QUERY_LIMITED_INFORMATION` to verify the exact executable path, and addressed `WM_KEYDOWN`/`WM_KEYUP` messages.

## Scope and observation

Allowed actions are fixed at both the Swift and C layers:

| Swift action | Key | Maximum intended pulse |
| --- | --- | --- |
| `diagnosticBackpack` | B | 30 ms |
| `forward` | W | 120 ms |
| `turnLeft` | A | 100 ms |
| `turnRight` | D | 100 ms |
| `interact` | X | 30 ms |
| `focusNext` | Ctrl+Right | 50 ms total |
| `focusPrevious` | Ctrl+Left | 50 ms total |
| `focusAbove` | Ctrl+Up | 50 ms total |
| `selectFocused` | Space | 30 ms |

There are no arbitrary keys, modifier combinations, strings or travel/shop keys. Ctrl is available only as part of the three fixed focus-navigation actions. Space is available only as `selectFocused` with fresh coordinator evidence of a focused spell, a focused enemy, or a revalidated dialogue advance. Dialogue evidence must name exactly More, Next or Continue; the coordinator must also establish one unambiguous advance control with no Accept, Decline or commerce option. This does not authorize accepting side quests or choosing among dialogue options. Adding another action requires a source change and separate evidence that the intended game interaction works safely.

The B diagnostic was observed opening the actual game's backpack. A later Ctrl+Right trial enlarged adjacent Dark Sprite cards, confirming keyboard focus navigation in the actual game. The installed input configuration identifies Ctrl+Left, Ctrl+Right and Ctrl+Up as navigation keys and Space as selection. Those findings establish focus navigation; a submitted spell/cast still requires a separate game observation. Native/macOS addressed mouse-event and Win32 hover tests did not establish a working spell-card click route. A queued key receipt never claims that a spell, dialogue or quest action succeeded. The caller must read a fresh game frame/log observation before deciding what to do next.

## API and Stop

```swift
let receipt = try await OfficialWindowKeys.shared.perform(.diagnosticBackpack, in: verifiedWindow)
// receipt.gameEffectConfirmed remains false: observe the game to confirm.
try await OfficialWindowKeys.shared.stop()

let evidence = OfficialKeyEvidence(frame: freshPlanningFrame, context: .combatPlanning, label: "Planning")
let navigation = try await OfficialWindowKeys.shared.perform(.focusNext, in: verifiedWindow, evidence: evidence)
// Re-observe an enlarged focused spell before creating .focusedSpell evidence.
```

The actor serializes actions. It checks the signed official native window, uniquely matches its exact title and global frame to a runtime window, and revalidates the process image, window class, HWND, PID, client size and outer geometry before input. Focus actions require a coordinator observation of the same window no older than two seconds; selection requires a nonempty focused-spell/focused-enemy label or the narrow dialogue-advance evidence described above, not a general planning frame or an ordinary enemy nameplate. Dialogue evidence cannot authorize Ctrl navigation. Expired evidence signals cancellation even during helper launch. Minimized, disabled, ambiguous, foreground or changed targets are refused. The runtime path and bottle are fixed to the official installation; inherited runtime-routing overrides are removed.

After a successful released pulse, the actor retains the exact native/runtime window binding for up to ten seconds since its last validation. A subsequent action uses one helper launch: the helper still checks all identity and geometry constraints before sending anything. Stop or a failed helper operation discards the binding, and a changed native window or expired binding requires a new inspection. A refusal is never retried automatically. Six read-only fresh-process inspections on the development Mac took 358–552 ms (median 367 ms), so this removes roughly one such startup from each repeated action. These measurements are inspection latency, not a game-response guarantee. Each action still requires its own fresh observation; keys are not queued in an unobserved batch.

The helper checks cancellation during its short pulse and queues all owned key-ups even if Stop, target geometry changes or game focus changes. Ctrl navigation releases the arrow first and then Ctrl; a refused arrow key-down or cancellation between Ctrl and arrow still releases Ctrl. Separate modifier-down/up fields are validated in the receipt. Swift Stop and task cancellation await all releases before returning. A missing/mismatched key-up receipt blocks further keys for the actor's session. It does not repeatedly send key-down. If the original window is destroyed or its handle is reused, the helper does not send release to an unrelated window. The reported `heldMilliseconds` is the helper's queueing interval, not a claim about physical key state or game timing.

User pointer movement and switching between other applications are allowed; no pointer restoration is attempted. Bringing the game to the foreground cancels the pulse. Successful and pre-input-refused operations remove their private temporary directory. When release is unconfirmed, the cancellation token and diagnostic log are retained so a delayed helper still sees Stop.

## Reproducible verification

```sh
python3 Tools/OfficialWindowKeys/build.py
python3 Tools/OfficialWindowKeys/verify.py
swift test --filter OfficialWindowKeysTests
swift test --filter OfficialKeyEvidenceTests
swift test --filter OfficialKeyBindingCacheTests
```

The build uses installed Apple clang for Windows COFF and the installed Rust LLVM linker. Import libraries are generated from public API names; no runtime DLL or third-party package is downloaded. The linker uses reproducible output mode. `build-manifest.json` records tool versions, output size and hash. Two consecutive builds matched exactly during verification.

The C protocol test compiles the actual pulse state machine with fake Win32 APIs. It exercises the fixed allowlist, key/scancode bits, short pulses, cancellation before/downstream of key-down, foreground changes, destroyed targets, failed key-up, and parameter rejection. It sends no real window messages. Separate self-owned scratch windows demonstrated addressed mouse and B-key message receipt while another Mac app remained frontmost and the physical pointer stayed unchanged; those scratch results are evidence for message delivery, not general game support.

The installed `InputBindings.xml` also maps Ctrl+Space to the generic `NavigateSelect` action, alongside plain Space; this backend deliberately exposes only its tested fixed action set above. The installed action/localization data labels these as general interface navigation and does not specify which enemy should receive a spell. The [official keyboard guide](https://www.wizard101.com/w101playersguide/keyboardshortcuts) documents ordinary shortcuts such as B and X but does not establish a keyboard enemy-selection sequence. Game observations, not the existence of a binding, must establish that sequence.

Primary API references: [window messages](https://learn.microsoft.com/en-us/windows/win32/winmsg/about-messages-and-message-queues), [WM_KEYDOWN](https://learn.microsoft.com/en-us/windows/win32/inputdev/wm-keydown), [WM_KEYUP](https://learn.microsoft.com/en-us/windows/win32/inputdev/wm-keyup), [QueryFullProcessImageNameW](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-queryfullprocessimagenamew), [PostMessageW](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-postmessagew).
