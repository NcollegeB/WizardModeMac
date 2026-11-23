# Fixed background keys through the official runtime

The native Swift app can address ordinary keyboard window messages through the compatibility runtime already included inside the signed official Wizard101 Mac app. A separately installed CrossOver app is not used. The helper is compiled from the small C source in `Tools/OfficialWindowKeys/` and packaged as `OfficialWindowKeys.exe` (9 KB) in the app's Resources directory. SwiftPM tests and CLI builds use the same resource through `Bundle.module`.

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

There are no arbitrary keys, modifiers, strings, travel/shop keys, combat selection keys or dialogue Space actions. Adding another key requires a source change and separate evidence that the intended game interaction works safely.

The B diagnostic was observed opening the actual game's backpack through the fixed window-message route. That proves this specific game behavior; it does not prove movement, questing or combat automation. Native/macOS addressed mouse-event and Win32 hover tests did not establish a working spell-card click route. A queued key receipt never claims that a spell, dialogue or quest action succeeded. The caller must read a fresh game frame/log observation before deciding what to do next.

## API and Stop

```swift
let receipt = try await OfficialWindowKeys.shared.perform(.diagnosticBackpack, in: verifiedWindow)
// receipt.gameEffectConfirmed remains false: observe the game to confirm.
try await OfficialWindowKeys.shared.stop()
```

The actor serializes actions. It checks the signed official native window, uniquely matches its exact title and global frame to a runtime window, and revalidates the process image, window class, HWND, PID, client size and outer geometry before input. Minimized, disabled, ambiguous, foreground or changed targets are refused. The runtime path and bottle are fixed to the official installation; inherited runtime-routing overrides are removed.

The helper checks cancellation during its short pulse and queues the owned key-up even if Stop, target geometry changes or game focus changes. Swift Stop and task cancellation await that completion before returning. A missing/mismatched key-up receipt blocks further keys for the actor's session. It does not repeatedly send key-down. If the original window is destroyed or its handle is reused, the helper does not send release to an unrelated window.

User pointer movement and switching between other applications are allowed; no pointer restoration is attempted. Bringing the game to the foreground cancels the pulse. Successful and pre-input-refused operations remove their private temporary directory. When release is unconfirmed, the cancellation token and diagnostic log are retained so a delayed helper still sees Stop.

## Reproducible verification

```sh
python3 Tools/OfficialWindowKeys/build.py
python3 Tools/OfficialWindowKeys/verify.py
swift test --filter OfficialWindowKeysTests
```

The build uses installed Apple clang for Windows COFF and the installed Rust LLVM linker. Import libraries are generated from public API names; no runtime DLL or third-party package is downloaded. The linker uses reproducible output mode. `build-manifest.json` records tool versions, output size and hash. Two consecutive builds matched exactly during verification.

The C protocol test compiles the actual pulse state machine with fake Win32 APIs. It exercises the fixed allowlist, key/scancode bits, short pulses, cancellation before/downstream of key-down, foreground changes, destroyed targets, failed key-up, and parameter rejection. It sends no real window messages. Separate self-owned scratch windows demonstrated addressed mouse and B-key message receipt while another Mac app remained frontmost and the physical pointer stayed unchanged; those scratch results are evidence for message delivery, not general game support.

Primary API references: [window messages](https://learn.microsoft.com/en-us/windows/win32/winmsg/about-messages-and-message-queues), [WM_KEYDOWN](https://learn.microsoft.com/en-us/windows/win32/inputdev/wm-keydown), [WM_KEYUP](https://learn.microsoft.com/en-us/windows/win32/inputdev/wm-keyup), [QueryFullProcessImageNameW](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-queryfullprocessimagenamew), [PostMessageW](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-postmessagew).
