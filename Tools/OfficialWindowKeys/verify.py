"""Reproducible build and fake-API C protocol tests. Sends no real UI input."""
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent.parent
context=runpy.run_path(str(HERE/'build.py'))
binary=ROOT/'Sources/WizardModeCore/Resources/OfficialWindowKeys.exe'
first=hashlib.sha256(binary.read_bytes()).hexdigest()
runpy.run_path(str(HERE/'build.py'))
assert first==hashlib.sha256(binary.read_bytes()).hexdigest(),'nonreproducible build'
build=context['BUILD'];lld=context['LLD']
obj=build/'protocol-test.obj';exe=build/'protocol-test.exe'
subprocess.run(['clang','--target=x86_64-pc-windows-msvc','-ffreestanding','-fno-builtin','-fno-stack-protector','-fno-ident','-Os','-c',str(HERE/'protocol-test.c'),'-o',str(obj)],check=True)
subprocess.run([str(lld),'-flavor','link','/entry:mainCRTStartup','/subsystem:windows','/nodefaultlib','/machine:x64','/Brepro',f'/out:{exe}',str(obj),str(build/'kernel32.lib'),str(build/'shell32.lib')],check=True)
result=build/'protocol-test-result.json'
env={k:v for k,v in os.environ.items() if not k.startswith(('CX_','WINE','DYLD_'))}
env.update(CX_BOTTLE_PATH=str(Path.home()/'Library/Application Support/Wizard101/Bottles'),WINEDEBUG='-all',MVK_CONFIG_LOG_LEVEL='0')
runtime='/Applications/Wizard101.app/Contents/SharedSupport/wizard101/Wizard101/wine'
subprocess.run([runtime,'--bottle','wizard101',str(exe),'Z:'+str(result).replace('/','\\')],env=env,check=True,capture_output=True,timeout=10)
data=json.loads(result.read_text())
assert data['failures']==0 and data['realInputSent'] is False,data
data['reproducibleSHA256']=first
print(json.dumps(data,indent=2))
