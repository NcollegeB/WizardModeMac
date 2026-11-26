/* Minimal python.exe equivalent for the CPython runtime shipped inside the
   upstream Deimos release. It only forwards the command line to Py_Main. */
typedef unsigned short wchar_t;
__declspec(dllimport) wchar_t *__stdcall GetCommandLineW(void);
__declspec(dllimport) void __stdcall ExitProcess(unsigned int);
__declspec(dllimport) wchar_t **__stdcall CommandLineToArgvW(const wchar_t *, int *);
__declspec(dllimport) int Py_Main(int, wchar_t **);
void mainCRTStartup(void) {
    int argc = 0;
    wchar_t **argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    ExitProcess((unsigned int)Py_Main(argc, argv));
}
