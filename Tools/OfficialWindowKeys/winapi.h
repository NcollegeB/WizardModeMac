/* Documented Win32 declarations required by this scratch/UI-message prototype.
 */
typedef unsigned int DWORD, UINT;
typedef int BOOL, LONG;
typedef unsigned short WCHAR, ATOM;
typedef unsigned long long UPTR;
typedef UPTR HWND, HANDLE, HINSTANCE, WPARAM, LPARAM, LRESULT;
typedef struct {
  LONG x, y;
} POINT;
typedef struct {
  LONG left, top, right, bottom;
} RECT;
typedef struct {
  HWND hwnd;
  UINT message;
  WPARAM wParam;
  LPARAM lParam;
  DWORD time;
  POINT pt;
  DWORD private_;
} MSG;
typedef LRESULT (*WNDPROC)(HWND, UINT, WPARAM, LPARAM);
typedef struct {
  UINT cbSize, style;
  WNDPROC proc;
  int cbClsExtra, cbWndExtra;
  HINSTANCE instance;
  HANDLE icon, cursor, background;
  const WCHAR *menu, *className;
  HANDLE smallIcon;
} WNDCLASSEXW;
#ifndef API
#define API __declspec(dllimport)
#endif
API HINSTANCE GetModuleHandleW(const WCHAR *);
API WCHAR *GetCommandLineW(void);
API WCHAR **CommandLineToArgvW(const WCHAR *, int *);
API void ExitProcess(UINT);
API DWORD GetCurrentProcessId(void);
API DWORD GetTickCount(void);
API HANDLE CreateFileW(const WCHAR *, DWORD, DWORD, void *, DWORD, DWORD,
                       HANDLE);
API BOOL WriteFile(HANDLE, const void *, DWORD, DWORD *, void *);
API BOOL ReadFile(HANDLE, void *, DWORD, DWORD *, void *);
API BOOL CloseHandle(HANDLE);
API ATOM RegisterClassExW(const WNDCLASSEXW *);
API HWND CreateWindowExW(DWORD, const WCHAR *, const WCHAR *, DWORD, int, int,
                         int, int, HWND, HANDLE, HINSTANCE, void *);
API BOOL ShowWindow(HWND, int);
API BOOL SetWindowPos(HWND, HWND, int, int, int, int, UINT);
API BOOL DestroyWindow(HWND);
API void PostQuitMessage(int);
API BOOL GetMessageW(MSG *, HWND, UINT, UINT);
API BOOL TranslateMessage(const MSG *);
API LRESULT DispatchMessageW(const MSG *);
API LRESULT DefWindowProcW(HWND, UINT, WPARAM, LPARAM);
API BOOL PostMessageW(HWND, UINT, WPARAM, LPARAM);
API BOOL SetWindowTextW(HWND, const WCHAR *);
API BOOL GetClientRect(HWND, RECT *);
API BOOL GetWindowRect(HWND, RECT *);
API BOOL ClientToScreen(HWND, POINT *);
API BOOL GetCursorPos(POINT *);
API HWND GetForegroundWindow(void);
API DWORD GetWindowThreadProcessId(HWND, DWORD *);
API BOOL IsWindowVisible(HWND);
API BOOL IsIconic(HWND);
API BOOL IsWindowEnabled(HWND);
API UPTR SetTimer(HWND, UPTR, UINT, void *);
API BOOL KillTimer(HWND, UPTR);
API BOOL EnumWindows(BOOL (*)(HWND, LPARAM), LPARAM);
API int GetWindowTextW(HWND, WCHAR *, int);
API int GetWindowTextLengthW(HWND);
API int GetClassNameW(HWND, WCHAR *, int);
API BOOL IsWindow(HWND);
API HWND GetAncestor(HWND, UINT);
API HANDLE OpenProcess(DWORD, BOOL, DWORD);
API BOOL QueryFullProcessImageNameW(HANDLE, DWORD, WCHAR *, DWORD *);
API DWORD GetLastError(void);
API void Sleep(DWORD);
API UINT MapVirtualKeyW(UINT, UINT);

static int length(const char *s) {
  int n = 0;
  while (s[n])
    ++n;
  return n;
}
static int wideEqual(const WCHAR *a, const WCHAR *b) {
  while (*a && *a == *b) {
    ++a;
    ++b;
  }
  return *a == *b;
}
static int writeText(const WCHAR *path, const char *data) {
  HANDLE h = CreateFileW(path, 0x40000000, 1, 0, 2, 0, 0);
  DWORD written = 0;
  if (h == (HANDLE)-1)
    return 0;
  BOOL ok = WriteFile(h, data, length(data), &written, 0);
  CloseHandle(h);
  return ok && written == (DWORD)length(data);
}
static char *number(char *out, UPTR value) {
  char reversed[24];
  int n = 0;
  do {
    reversed[n++] = '0' + value % 10;
    value /= 10;
  } while (value);
  while (n)
    *out++ = reversed[--n];
  *out = 0;
  return out;
}
static char *append(char *out, const char *value) {
  while (*value)
    *out++ = *value++;
  *out = 0;
  return out;
}
static char *signedNumber(char *out, LONG value) {
  if (value < 0) {
    *out++ = '-';
    return number(out, -(UPTR)(long long)value);
  }
  return number(out, value);
}
