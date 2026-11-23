/* Actual C pulse state machine with fake Win32 APIs. Never enumerates/posts UI.
 */
#define API
#define mainCRTStartup bridgeEntry
#define GetCommandLineW FakeGetCommandLineW
#define CommandLineToArgvW FakeCommandLineToArgvW
#define ExitProcess FakeExitProcess
#define CreateFileW FakeCreateFileW
#define WriteFile FakeWriteFile
#define CloseHandle FakeCloseHandle
#define OpenProcess FakeOpenProcess
#define QueryFullProcessImageNameW FakeQueryFullProcessImageNameW
#define GetCurrentProcessId FakeGetCurrentProcessId
#define GetTickCount FakeGetTickCount
#define Sleep FakeSleep
#define EnumWindows FakeEnumWindows
#define IsWindow FakeIsWindow
#define IsWindowVisible FakeIsWindowVisible
#define IsIconic FakeIsIconic
#define IsWindowEnabled FakeIsWindowEnabled
#define GetAncestor FakeGetAncestor
#define GetWindowThreadProcessId FakeGetWindowThreadProcessId
#define GetWindowTextW FakeGetWindowTextW
#define GetWindowTextLengthW FakeGetWindowTextLengthW
#define GetClassNameW FakeGetClassNameW
#define GetClientRect FakeGetClientRect
#define GetWindowRect FakeGetWindowRect
#define ClientToScreen FakeClientToScreen
#define GetCursorPos FakeGetCursorPos
#define GetForegroundWindow FakeGetForegroundWindow
#define PostMessageW FakePostMessageW
#define MapVirtualKeyW FakeMapVirtualKeyW
#include "bridge.c"

static DWORD ticks;
static UINT exitCode;
static int scenario, downCalls, upCalls, modifierDownCalls, modifierUpCalls,
    failures, checks;
static UINT sentKey;
static LPARAM sentDown, sentUp, sentModifierDown, sentModifierUp;
static char receipt[2048];
static WCHAR *arguments[] = {
    L"fake",      L"pulse", L"result", L"forward", L"stop", L"123",  L"17",
    L"Wizard101", L"1920",  L"1243",   L"0",       L"0",    L"1920", L"1243"};
static void copyWide(WCHAR *out, const WCHAR *in) {
  while ((*out++ = *in++))
    ;
}
static int contains(const char *hay, const char *needle) {
  for (; *hay; hay++) {
    const char *a = hay, *b = needle;
    while (*a && *a == *b) {
      a++;
      b++;
    }
    if (!*b)
      return 1;
  }
  return 0;
}
static void check(int condition) {
  checks++;
  if (!condition)
    failures++;
}
WCHAR *FakeGetCommandLineW(void) { return L"fake"; }
WCHAR **FakeCommandLineToArgvW(const WCHAR *s, int *n) {
  *n = 14;
  return arguments;
}
void FakeExitProcess(UINT code) { exitCode = code; }
HANDLE FakeCreateFileW(const WCHAR *path, DWORD access, DWORD share, void *sec,
                       DWORD creation, DWORD attributes, HANDLE template_) {
  if (wideEqual(path, L"stop"))
    return scenario == 1 || (scenario == 2 && ticks >= 20) ||
                   (scenario == 8 && ticks >= 5)
               ? 3
               : (HANDLE)-1;
  return 1;
}
BOOL FakeWriteFile(HANDLE h, const void *data, DWORD size, DWORD *written,
                   void *overlapped) {
  const char *p = data;
  for (DWORD i = 0; i < size && i < 2047; i++)
    receipt[i] = p[i];
  receipt[size < 2048 ? size : 2047] = 0;
  *written = size;
  return 1;
}
BOOL FakeCloseHandle(HANDLE h) { return 1; }
HANDLE FakeOpenProcess(DWORD access, BOOL inherit, DWORD pid) {
  check(access == 0x1000 && pid == 17 && !inherit);
  return 2;
}
BOOL FakeQueryFullProcessImageNameW(HANDLE h, DWORD flags, WCHAR *out,
                                    DWORD *n) {
  copyWide(out, officialImage);
  *n = 85;
  return 1;
}
DWORD FakeGetCurrentProcessId(void) { return 99; }
DWORD FakeGetTickCount(void) { return ticks; }
void FakeSleep(DWORD delay) { ticks += delay; }
BOOL FakeEnumWindows(BOOL (*callback)(HWND, LPARAM), LPARAM parameter) {
  return callback(123, parameter);
}
BOOL FakeIsWindow(HWND h) {
  return h == 123 && !(scenario == 4 && ticks >= 10);
}
BOOL FakeIsWindowVisible(HWND h) { return 1; }
BOOL FakeIsIconic(HWND h) { return 0; }
BOOL FakeIsWindowEnabled(HWND h) { return 1; }
HWND FakeGetAncestor(HWND h, UINT flag) { return h; }
DWORD FakeGetWindowThreadProcessId(HWND h, DWORD *pid) {
  *pid = 17;
  return 1;
}
int FakeGetWindowTextW(HWND h, WCHAR *out, int max) {
  copyWide(out, L"Wizard101");
  return 9;
}
int FakeGetWindowTextLengthW(HWND h) { return 9; }
int FakeGetClassNameW(HWND h, WCHAR *out, int max) {
  copyWide(out, L"Wizard Graphical Client");
  return 23;
}
BOOL FakeGetClientRect(HWND h, RECT *r) {
  r->left = r->top = 0;
  r->right = 1920;
  r->bottom = 1243;
  return 1;
}
BOOL FakeGetWindowRect(HWND h, RECT *r) { return FakeGetClientRect(h, r); }
BOOL FakeClientToScreen(HWND h, POINT *p) {
  p->x = p->y = 0;
  return 1;
}
BOOL FakeGetCursorPos(POINT *p) {
  p->x = 10;
  p->y = 20;
  return 1;
}
HWND FakeGetForegroundWindow(void) {
  return (scenario == 3 && ticks >= 10) || (scenario == 9 && ticks >= 5) ? 123
                                                                         : 0;
}
BOOL FakePostMessageW(HWND h, UINT message, WPARAM key, LPARAM bits) {
  check(h == 123);
  if (key == 0x11) {
    if (message == 0x100) {
      modifierDownCalls++;
      sentModifierDown = bits;
      return 1;
    }
    if (message == 0x101) {
      modifierUpCalls++;
      sentModifierUp = bits;
      return scenario != 7;
    }
    check(0);
    return 0;
  }
  sentKey = key;
  if (message == 0x100) {
    downCalls++;
    sentDown = bits;
    return scenario != 6;
  }
  if (message == 0x101) {
    upCalls++;
    sentUp = bits;
    return scenario != 5;
  }
  check(0);
  return 0;
}
UINT FakeMapVirtualKeyW(UINT key, UINT type) {
  check(type == 0);
  return key == 0x11 ? 0x1d : 0x30;
}
static void run(int kind, const WCHAR *action) {
  scenario = kind;
  ticks = 0;
  exitCode = 99;
  downCalls = upCalls = modifierDownCalls = modifierUpCalls = 0;
  sentDown = sentUp = sentModifierDown = sentModifierUp = 0;
  receipt[0] = 0;
  matches = candidates = mode = 0;
  arguments[3] = (WCHAR *)action;
  bridgeEntry();
}

#undef mainCRTStartup
#undef GetCommandLineW
#undef CommandLineToArgvW
#undef ExitProcess
#undef CreateFileW
#undef WriteFile
#undef CloseHandle
__declspec(dllimport) WCHAR *GetCommandLineW(void);
__declspec(dllimport) WCHAR **CommandLineToArgvW(const WCHAR *, int *);
__declspec(dllimport) void ExitProcess(UINT);
__declspec(dllimport) HANDLE CreateFileW(const WCHAR *, DWORD, DWORD, void *,
                                         DWORD, DWORD, HANDLE);
__declspec(dllimport) BOOL WriteFile(HANDLE, const void *, DWORD, DWORD *,
                                     void *);
__declspec(dllimport) BOOL CloseHandle(HANDLE);
void mainCRTStartup(void) {
  int count = 0;
  WCHAR **args = CommandLineToArgvW(GetCommandLineW(), &count);
  if (count != 2)
    ExitProcess(2);
  const WCHAR *actions[] = {L"backpack", L"forward", L"left", L"right",
                            L"interact"};
  UINT keys[] = {0x42, 0x57, 0x41, 0x44, 0x58};
  for (int i = 0; i < 5; i++) {
    run(0, actions[i]);
    check(exitCode == 0 && downCalls == 1 && upCalls == 1 &&
          sentKey == keys[i]);
    check(ticks <= 160);
    check(sentDown == 0x00300001 && sentUp == 0xc0300001);
    check(contains(receipt, "\"keyUpQueued\":true"));
  }
  const WCHAR *navigation[] = {L"focus-next", L"focus-previous",
                               L"focus-above"};
  UINT arrows[] = {0x27, 0x25, 0x26};
  for (int i = 0; i < 3; i++) {
    run(0, navigation[i]);
    check(exitCode == 0 && downCalls == 1 && upCalls == 1 &&
          modifierDownCalls == 1 && modifierUpCalls == 1 &&
          sentKey == arrows[i]);
    check(ticks == 50 && sentDown == 0x01300001 && sentUp == 0xc1300001 &&
          sentModifierDown == 0x001d0001 && sentModifierUp == 0xc01d0001);
    check(contains(receipt, "\"modifierUpQueued\":true"));
  }
  run(0, L"select-focused");
  check(exitCode == 0 && sentKey == 0x20 && modifierDownCalls == 0 &&
        modifierUpCalls == 0 && ticks == 30);
  run(1, L"forward");
  check(downCalls == 0 && upCalls == 0 && exitCode == 0 &&
        contains(receipt, "\"cancelled\":true"));
  run(2, L"forward");
  check(downCalls == 1 && upCalls == 1 && ticks == 20 &&
        contains(receipt, "\"cancelled\":true"));
  run(3, L"forward");
  check(downCalls == 1 && upCalls == 1 && ticks == 10 &&
        contains(receipt, "\"targetChanged\":true"));
  run(4, L"forward");
  check(downCalls == 1 && upCalls == 0 && exitCode == 5 &&
        contains(receipt, "\"keyUpQueued\":false"));
  run(5, L"forward");
  check(downCalls == 1 && upCalls == 1 && exitCode == 5 &&
        contains(receipt, "\"keyUpQueued\":false"));
  run(2, L"focus-next");
  check(downCalls == 1 && upCalls == 1 && modifierDownCalls == 1 &&
        modifierUpCalls == 1 && ticks == 20 &&
        contains(receipt, "\"cancelled\":true"));
  run(5, L"focus-next");
  check(downCalls == 1 && upCalls == 1 && modifierUpCalls == 1 &&
        exitCode == 5 && contains(receipt, "\"modifierUpQueued\":true"));
  run(6, L"focus-next");
  check(downCalls == 1 && upCalls == 0 && modifierDownCalls == 1 &&
        modifierUpCalls == 1 && exitCode == 4 &&
        contains(receipt, "\"primaryDownFailed\":true"));
  run(7, L"focus-next");
  check(upCalls == 1 && modifierUpCalls == 1 && exitCode == 5 &&
        contains(receipt, "\"modifierUpQueued\":false"));
  run(8, L"focus-next");
  check(downCalls == 0 && upCalls == 0 && modifierDownCalls == 1 &&
        modifierUpCalls == 1 && exitCode == 0 &&
        contains(receipt, "\"cancelled\":true"));
  run(9, L"focus-next");
  check(downCalls == 0 && upCalls == 0 && modifierDownCalls == 1 &&
        modifierUpCalls == 1 && exitCode == 0 &&
        contains(receipt, "\"targetChanged\":true"));
  check(!allowedAction(L"space") && !allowedAction(L"return") &&
        !allowedAction(L"1") && !allowedAction(L"shop"));
  UPTR v;
  check(!parseUnsigned(L"-1", &v) && !parseUnsigned(L"4294967296", &v) &&
        parseUnsigned(L"4294967295", &v));
  char report[160], *p = append(report, "{\"checks\":");
  p = number(p, checks);
  p = append(p, ",\"failures\":");
  p = number(p, failures);
  append(p, ",\"realInputSent\":false}");
  HANDLE file = CreateFileW(args[1], 0x40000000, 1, 0, 2, 0, 0);
  DWORD written = 0;
  WriteFile(file, report, length(report), &written, 0);
  CloseHandle(file);
  ExitProcess(failures ? 1 : 0);
}
