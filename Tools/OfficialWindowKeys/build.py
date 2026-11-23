"""Deterministic PE build; only documented APIs, no third-party runtime/DLL."""
import hashlib
import json
from pathlib import Path
import subprocess

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent.parent
BUILD=ROOT/'.build/official-window-keys'
BUILD.mkdir(parents=True,exist_ok=True)
SYSROOT=Path(subprocess.check_output(['rustc','--print','sysroot'],text=True).strip())
LLD=SYSROOT/'lib/rustlib/aarch64-apple-darwin/bin/rust-lld'
IMPORTS={
 'kernel32':['GetCommandLineW','ExitProcess','GetCurrentProcessId','GetTickCount','CreateFileW','WriteFile','CloseHandle','OpenProcess','QueryFullProcessImageNameW','Sleep'],
 'shell32':['CommandLineToArgvW'],
 'user32':['PostMessageW','GetClientRect','GetWindowRect','ClientToScreen','GetCursorPos','GetForegroundWindow','GetWindowThreadProcessId','IsWindowVisible','IsIconic','IsWindowEnabled','EnumWindows','GetWindowTextW','GetWindowTextLengthW','GetClassNameW','IsWindow','GetAncestor','MapVirtualKeyW']}
for library,names in IMPORTS.items():
    definition=BUILD/f'{library}.def'
    definition.write_text(f'LIBRARY {library}.dll\nEXPORTS\n'+'\n'.join(names)+'\n')
    subprocess.run([str(LLD),'-flavor','link','/lib',f'/def:{definition}','/machine:x64',f'/out:{BUILD/library}.lib'],check=True)
obj=BUILD/'bridge.obj'
subprocess.run(['clang','--target=x86_64-pc-windows-msvc','-ffreestanding','-fno-builtin','-fno-stack-protector','-fno-ident','-Os','-c',str(HERE/'bridge.c'),'-o',str(obj)],check=True)
out=ROOT/'Sources/WizardModeCore/Resources/OfficialWindowKeys.exe'
out.parent.mkdir(parents=True,exist_ok=True)
subprocess.run([str(LLD),'-flavor','link','/entry:mainCRTStartup','/subsystem:windows','/nodefaultlib','/machine:x64','/Brepro',f'/out:{out}',str(obj),*[str(BUILD/f'{name}.lib') for name in IMPORTS]],check=True)
manifest={'sha256':hashlib.sha256(out.read_bytes()).hexdigest(),'bytes':out.stat().st_size,
          'clang':subprocess.check_output(['clang','--version'],text=True).splitlines()[0],
          'linker':subprocess.check_output([str(LLD),'-flavor','link','--version'],text=True).strip()}
(HERE/'build-manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
print(json.dumps(manifest,indent=2))
