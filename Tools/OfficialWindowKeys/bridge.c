/* Fixed documented window-key messages. No mouse, arbitrary text, or focus API. */
#include "winapi.h"
static const WCHAR officialImage[]=L"C:\\ProgramData\\KingsIsle Entertainment\\Wizard101\\Bin\\WizardGraphicalClient.exe";
static char outputBuffer[65536];static char *out;
static const WCHAR *outputPath,*expectedTitle;
static HWND expectedWindow;static DWORD expectedPID;
static UPTR expectedWidth,expectedHeight;static int mode,candidates,matches;
static const WCHAR *cancelPath,*actionName;static UINT keyCode,holdMS;
static RECT expectedOuter;

typedef struct{HWND hwnd;DWORD pid;RECT client,outer;POINT origin;WCHAR title[256],className[256],image[512];} Window;
static WCHAR lower(WCHAR c){return c>='A' && c<='Z'?c+32:c;}
static int equalInsensitive(const WCHAR*a,const WCHAR*b){while(*a && lower(*a)==lower(*b)){a++;b++;}return lower(*a)==lower(*b);}
static int parseUnsigned(const WCHAR*s,UPTR*result){UPTR n=0;if(!*s)return 0;while(*s){if(*s<'0'||*s>'9'||n>0xffffffffULL/10)return 0;n=n*10+(*s++-'0');if(n>0xffffffffULL)return 0;}*result=n;return 1;}
static int parseSigned(const WCHAR*s,LONG*result){int negative=*s=='-';UPTR value;if(negative)s++;if(!parseUnsigned(s,&value)||value>(negative?2147483648ULL:2147483647ULL))return 0;*result=negative?-(long long)value:value;return 1;}
static int cancelled(void){HANDLE h=CreateFileW(cancelPath,0x80000000,1,0,3,0,0);if(h==(HANDLE)-1)return 0;CloseHandle(h);return 1;}
static int allowedAction(const WCHAR*s){
 if(wideEqual(s,L"backpack")){keyCode=0x42;holdMS=30;return 1;}
 if(wideEqual(s,L"forward")){keyCode=0x57;holdMS=120;return 1;}
 if(wideEqual(s,L"left")){keyCode=0x41;holdMS=100;return 1;}
 if(wideEqual(s,L"right")){keyCode=0x44;holdMS=100;return 1;}
 if(wideEqual(s,L"interact")){keyCode=0x58;holdMS=30;return 1;}
 return 0;
}
static char *jsonString(char*p,const WCHAR*s){const char hex[]="0123456789abcdef";*p++='"';while(*s){WCHAR c=*s++;if(c=='"'||c=='\\'){*p++='\\';*p++=c;}else if(c<32 || c>126){*p++='\\';*p++='u';for(int shift=12;shift>=0;shift-=4)*p++=hex[(c>>shift)&15];}else *p++=c;}*p++='"';*p=0;return p;}
static void error(const char*reason,UINT code){out=append(outputBuffer,"{\"ok\":false,\"error\":\"");out=append(out,reason);append(out,"\"}");writeText(outputPath,outputBuffer);ExitProcess(code);}
static int inspectWindow(HWND hwnd,Window*w){
 if(!IsWindow(hwnd)||!IsWindowVisible(hwnd)||IsIconic(hwnd)||!IsWindowEnabled(hwnd)||GetAncestor(hwnd,2)!=hwnd)return 0;
 DWORD pid=0;GetWindowThreadProcessId(hwnd,&pid);if(!pid || pid==GetCurrentProcessId())return 0;
 int titleLength=GetWindowTextLengthW(hwnd);if(titleLength<=0 || titleLength>=256)return 0;
 // This handle grants only executable-name metadata. No memory, VM, debug,
 // thread, duplication, synchronization, or write rights are requested.
 HANDLE process=OpenProcess(0x1000,0,pid);if(!process)return 0;
 DWORD size=512;BOOL queried=QueryFullProcessImageNameW(process,0,w->image,&size);CloseHandle(process);
 if(!queried || size>=512 || !equalInsensitive(w->image,officialImage))return 0;
 if(!GetWindowTextW(hwnd,w->title,256)||!GetClassNameW(hwnd,w->className,256))return 0;
 if(!wideEqual(w->className,L"Wizard Graphical Client"))return 0;
 w->hwnd=hwnd;w->pid=pid;w->origin.x=w->origin.y=0;
 return GetClientRect(hwnd,&w->client)&&GetWindowRect(hwnd,&w->outer)&&ClientToScreen(hwnd,&w->origin)
  && w->client.left==0 && w->client.top==0 && w->client.right>0 && w->client.bottom>0;
}
static int sameObservation(Window*w){return w->pid==expectedPID && wideEqual(w->title,expectedTitle)
 && w->client.right==(LONG)expectedWidth && w->client.bottom==(LONG)expectedHeight;}
static int sameOuter(Window*w){return w->outer.left==expectedOuter.left && w->outer.top==expectedOuter.top && w->outer.right==expectedOuter.right && w->outer.bottom==expectedOuter.bottom;}
static char* rectJSON(char*p,RECT r){p=append(p,"[");p=signedNumber(p,r.left);p=append(p,",");p=signedNumber(p,r.top);p=append(p,",");p=signedNumber(p,r.right);p=append(p,",");p=signedNumber(p,r.bottom);return append(p,"]");}
static BOOL enumerate(HWND hwnd,LPARAM unused){
 Window w;if(!inspectWindow(hwnd,&w))return 1;
 if(mode==1){if(sameObservation(&w))matches++;return 1;}
 if(candidates>=16)return 0;
 if(candidates++)out=append(out,",");
 out=append(out,"{\"hwnd\":");out=number(out,hwnd);out=append(out,",\"pid\":");out=number(out,w.pid);
 out=append(out,",\"title\":");out=jsonString(out,w.title);out=append(out,",\"class\":");out=jsonString(out,w.className);
 out=append(out,",\"image\":");out=jsonString(out,w.image);out=append(out,",\"client\":");out=rectJSON(out,w.client);out=append(out,",\"outer\":");out=rectJSON(out,w.outer);
 out=append(out,",\"clientOrigin\":[");out=signedNumber(out,w.origin.x);out=append(out,",");out=signedNumber(out,w.origin.y);out=append(out,"]}");return 1;
}
void mainCRTStartup(void){
 int argc=0;WCHAR**argv=CommandLineToArgvW(GetCommandLineW(),&argc);if(argc<3)ExitProcess(2);outputPath=argv[2];
 if(wideEqual(argv[1],L"inspect") && argc==3){
  out=append(outputBuffer,"{\"ok\":true,\"version\":1,\"windows\":[");EnumWindows(enumerate,0);out=append(out,"],\"count\":");out=number(out,candidates);append(out,"}");writeText(outputPath,outputBuffer);ExitProcess(0);
 }
 if(!wideEqual(argv[1],L"pulse") || argc!=14)error("only inspect or a fixed fully matched key pulse is supported",2);
 actionName=argv[3];cancelPath=argv[4];if(!allowedAction(actionName)||holdMS>160)error("key action is not allowed",2);
 UPTR pid;if(!parseUnsigned(argv[5],&expectedWindow)||!parseUnsigned(argv[6],&pid)||!parseUnsigned(argv[8],&expectedWidth)
 ||!parseUnsigned(argv[9],&expectedHeight)||!parseSigned(argv[10],&expectedOuter.left)||!parseSigned(argv[11],&expectedOuter.top)
 ||!parseSigned(argv[12],&expectedOuter.right)||!parseSigned(argv[13],&expectedOuter.bottom))error("invalid identity or geometry argument",2);
 expectedPID=(DWORD)pid;expectedTitle=argv[7];
 if(!expectedWindow||!pid||!expectedWidth||!expectedHeight)error("invalid HWND, PID or client size",2);
 mode=1;EnumWindows(enumerate,0);if(matches!=1)error("game window observation is absent or ambiguous",3);
 Window w;if(!inspectWindow(expectedWindow,&w)||!sameObservation(&w)||!sameOuter(&w))error("game window changed before key pulse",3);
 POINT before,after;if(!GetCursorPos(&before))error("cannot verify pointer state",3);
 HWND foreground=GetForegroundWindow();if(foreground==expectedWindow)error("probe requires the game window to remain in the background",3);
 UINT scan=MapVirtualKeyW(keyCode,0);if(!scan || scan>255)error("key scan code unavailable",4);
 LPARAM down=1|((UPTR)scan<<16);LPARAM up=down|0xc0000000ULL;
 BOOL wasCancelled=cancelled(),downQueued=0,upQueued=0,changed=0;
 DWORD started=GetTickCount();
 if(!wasCancelled){
  downQueued=PostMessageW(expectedWindow,0x0100,keyCode,down);
  if(!downQueued)error("key-down message refused; no retry",4);
  while(GetTickCount()-started<holdMS){
   if(cancelled()){wasCancelled=1;break;}
   if(!inspectWindow(expectedWindow,&w)||!sameObservation(&w)||!sameOuter(&w)||GetForegroundWindow()==expectedWindow){changed=1;break;}
   Sleep(5);
  }
  // Release even after cancellation or geometry/focus changes. Revalidate HWND
  // ownership and executable identity only; do not send to a reused handle.
  DWORD owner=0;GetWindowThreadProcessId(expectedWindow,&owner);
  if(owner==expectedPID && IsWindow(expectedWindow)){
   HANDLE process=OpenProcess(0x1000,0,owner);DWORD n=512;WCHAR image[512];
   if(process){BOOL valid=QueryFullProcessImageNameW(process,0,image,&n);CloseHandle(process);
    if(valid && n<512 && equalInsensitive(image,officialImage))upQueued=PostMessageW(expectedWindow,0x0101,keyCode,up);
   }
  }
 }
 GetCursorPos(&after);
 out=append(outputBuffer,"{\"ok\":");out=append(out,!downQueued||upQueued?"true":"false");out=append(out,",\"version\":1,\"action\":");out=jsonString(out,actionName);
 out=append(out,",\"keyDownQueued\":");out=append(out,downQueued?"true":"false");out=append(out,",\"keyUpQueued\":");out=append(out,upQueued?"true":"false");
 out=append(out,",\"cancelled\":");out=append(out,wasCancelled?"true":"false");out=append(out,",\"targetChanged\":");out=append(out,changed?"true":"false");
 out=append(out,",\"heldMilliseconds\":");out=number(out,GetTickCount()-started);out=append(out,",\"gameEffectConfirmed\":false,\"pointerUnchanged\":");
 out=append(out,before.x==after.x && before.y==after.y?"true":"false");out=append(out,",\"foregroundUnchanged\":");out=append(out,foreground==GetForegroundWindow()?"true":"false");
 append(out,"}");writeText(outputPath,outputBuffer);ExitProcess(downQueued&&!upQueued?5:0);
}
