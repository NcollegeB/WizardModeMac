"""Assemble a Windows CPython runtime for the Deimos engine from the upstream release.

The pinned upstream checkout ships Deimos.exe, a PyInstaller bundle holding
python313.dll, the extension modules and every third-party package wizwalker
needs. This unpacks that bundle (no download) and adds a tiny launcher so the
official Wizard101 runtime can run the pinned Python *sources* directly.

    python3 Tools/DeimosRuntime/build.py [path/to/Deimos.exe]

prepare.sh runs this with the Deimos.exe of the pinned commit. The launcher is linked with
Rust's bundled lld (rustup, any Mac) or LLVM's lld-link, and compiled with clang.
"""
import marshal, shutil, struct, subprocess, sys, zlib
from pathlib import Path, PureWindowsPath

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
OUT = ROOT / '.build/deimos-runtime'
DEFAULT_EXE = ROOT / '.build/deimos-prepare/Deimos.exe'  # where prepare.sh puts it
MAGIC = b'MEI\014\013\012\013\016'
PYC_MAGIC = (3571).to_bytes(2, 'little') + b'\r\n'  # CPython 3.13


def unpack(exe: Path, out: Path):
    data = exe.read_bytes()
    pos = data.rfind(MAGIC)
    if pos < 0:
        raise SystemExit('Not a PyInstaller bundle')
    _, pkglen, toc, toclen, pyver, pylib = struct.unpack('!8sIIII64s', data[pos:pos + 88])
    if pyver != 313:
        raise SystemExit(f'Unexpected bundled Python {pyver}')
    start = pos + 88 - pkglen
    table = data[start + toc:start + toc + toclen]
    lib = out / 'lib'
    lib.mkdir(parents=True, exist_ok=True)
    i = 0
    while i < len(table):
        elen, epos, clen, _ulen, cflag, typ = struct.unpack('!IIIIBc', table[i:i + 18])
        name = table[i + 18:i + elen].rstrip(b'\0').decode()
        i += elen
        blob = data[start + epos:start + epos + clen]
        if cflag:
            blob = zlib.decompress(blob)
        if typ == b'b' or typ == b'x':
            rel = Path(*PureWindowsPath(name).parts)
            # DLLs the interpreter itself loads sit next to the launcher.
            top = len(rel.parts) == 1 and rel.suffix.lower() == '.dll' or rel.parts[0] == 'pywin32_system32'
            target = (out / rel.name) if top else (out / rel if rel.name == 'base_library.zip' else lib / rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(blob)
        elif typ == b'z':
            unpack_pyz(blob, lib)
        elif typ == b'm' and name == 'struct':
            # PyInstaller keeps this one stdlib module outside the archive.
            (lib / 'struct.pyc').write_bytes(PYC_MAGIC + b'\0' * 12 + blob)


def unpack_pyz(blob: bytes, lib: Path):
    if blob[:4] != b'PYZ\0':
        raise SystemExit('Unexpected module archive')
    magic = blob[4:8]
    if magic != PYC_MAGIC:
        raise SystemExit('Unexpected bytecode version')
    toc = marshal.loads(blob[struct.unpack('!I', blob[8:12])[0]:])
    for name, (ispkg, pos, length) in dict(toc).items():
        name = name.decode() if isinstance(name, bytes) else name
        rel = name.replace('.', '/') + ('/__init__.pyc' if ispkg == 1 else '.pyc')
        target = lib / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(magic + b'\0' * 12 + zlib.decompress(blob[pos:pos + length]))


def find_linker() -> list:
    """A COFF linker: Rust's own lld for this Mac (Apple silicon or Intel), else lld-link."""
    try:
        sysroot = Path(subprocess.check_output(['rustc', '--print', 'sysroot'], text=True).strip())
        info = subprocess.check_output(['rustc', '-vV'], text=True).splitlines()
        host = next(line.split(':', 1)[1].strip() for line in info if line.startswith('host:'))
        lld = sysroot / 'lib/rustlib' / host / 'bin/rust-lld'
        if lld.exists():
            return [str(lld), '-flavor', 'link']
    except (OSError, subprocess.CalledProcessError, StopIteration):
        pass
    lld_link = shutil.which('lld-link')
    if lld_link:
        return [lld_link]
    raise SystemExit('No linker for the launcher: install Rust (https://rustup.rs) or LLVM (lld-link).')


def launcher(out: Path):
    if not shutil.which('clang'):
        raise SystemExit('clang is needed for the launcher: install the Xcode command line tools (xcode-select --install).')
    link = find_linker()
    work = out / '_build'
    work.mkdir(exist_ok=True)
    libs = []
    for library, names in {'kernel32': ['GetCommandLineW', 'ExitProcess'], 'shell32': ['CommandLineToArgvW'], 'python313': ['Py_Main']}.items():
        definition = work / f'{library}.def'
        definition.write_text(f'LIBRARY {library}.dll\nEXPORTS\n' + '\n'.join(names) + '\n')
        subprocess.run([*link, '/lib', f'/def:{definition}', '/machine:x64', f'/out:{work / library}.lib'], check=True)
        libs.append(str(work / f'{library}.lib'))
    obj = work / 'pyrun.obj'
    subprocess.run(['clang', '--target=x86_64-pc-windows-msvc', '-ffreestanding', '-fno-builtin', '-fno-stack-protector', '-fno-ident', '-Os', '-c', str(HERE / 'pyrun.c'), '-o', str(obj)], check=True)
    subprocess.run([*link, '/entry:mainCRTStartup', '/subsystem:console', '/nodefaultlib', '/machine:x64', '/Brepro', f'/out:{out / "pyrun.exe"}', str(obj), *libs], check=True)
    shutil.rmtree(work)


def main():
    exe = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_EXE
    if not exe.is_file():
        raise SystemExit(f'{exe} not found. Run Tools/DeimosRuntime/prepare.sh, which takes it from the pinned Deimos commit.')
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    unpack(exe.resolve(), OUT)
    # Only third-party packages come from the release bundle. Deimos, wizwalker
    # and wizsprinter always run from the pinned source text.
    for name in ('wizwalker', 'src'):
        shutil.rmtree(OUT / 'lib' / name)
    # Isolated search path: the caller prepends the pinned source trees.
    (OUT / 'python313._pth').write_text('base_library.zip\nlib\nlib/win32\n')
    launcher(OUT)
    print(OUT)


if __name__ == '__main__':
    main()
