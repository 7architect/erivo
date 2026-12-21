import shutil
import subprocess
from pathlib import Path

import pytest
from symbolic.symcache import SymCache

from erivo.domains.releases.native import _build_symcaches


@pytest.mark.skipif(not shutil.which("gcc") or not shutil.which("nm"), reason="gcc and nm required")
def test_build_symcache_and_lookup(tmp_path: Path) -> None:
    source = tmp_path / "sample.c"
    binary = tmp_path / "sample"
    source.write_text(
        "#include <stdio.h>\n"
        "int helper(int x) { return x * 2; }\n"
        'int main(void) { printf("%d\\n", helper(21)); return 0; }\n'
    )
    subprocess.run(
        ["gcc", "-g", "-O0", "-o", str(binary), str(source)],
        check=True,
        capture_output=True,
    )

    built = _build_symcaches(binary.read_bytes())
    assert built
    debug_id, arch, file_format, cache = built[0]
    assert debug_id
    assert arch
    assert file_format == "elf"

    address = 0
    for line in subprocess.check_output(["nm", str(binary)], text=True).splitlines():
        if line.endswith(" helper"):
            address = int(line.split()[0], 16)
            break
    assert address

    match = SymCache.from_bytes(cache).lookup(address)[0]
    assert match.symbol == "helper"
    assert match.line == 2


@pytest.fixture(scope="module")
def windows_build(tmp_path_factory: pytest.TempPathFactory) -> Path:
    if not shutil.which("clang") or not shutil.which("lld-link"):
        pytest.skip("clang and lld-link are required to build PE/PDB")
    root = tmp_path_factory.mktemp("windows")
    # A single exported function at the beginning of .text. No Windows SDK or runtime needed.
    (root / "helper.c").write_text("__declspec(dllexport) int helper(void) { return 42; }\n")
    subprocess.run(
        [
            "clang",
            "--target=x86_64-pc-windows-msvc",
            "-g",
            "-gcodeview",
            "-c",
            "helper.c",
            "-o",
            "helper.obj",
        ],
        cwd=root,
        check=True,
    )
    subprocess.run(
        [
            "lld-link",
            "/nodefaultlib",
            "/entry:helper",
            "/subsystem:console",
            "/debug",
            "/out:helper.exe",
            "/pdb:helper.pdb",
            "helper.obj",
        ],
        cwd=root,
        check=True,
    )
    return root


@pytest.mark.parametrize("file_format", ["pdb", "breakpad"])
def test_windows_symbols_match_exported_function(windows_build: Path, file_format: str) -> None:
    pdb = windows_build / "helper.pdb"
    if file_format == "breakpad":
        if not shutil.which("dump_syms"):
            pytest.skip("Mozilla dump_syms is required to generate Breakpad symbols")
        symbols = subprocess.check_output(["dump_syms", pdb.name], cwd=windows_build)
    else:
        symbols = pdb.read_bytes()

    [pe] = _build_symcaches((windows_build / "helper.exe").read_bytes())
    debug_id, arch, kind, exports = pe
    assert debug_id and arch == "x86_64" and kind == "pe"
    assert SymCache.from_bytes(exports).lookup(0x1000)[0].symbol == "helper"

    [built] = _build_symcaches(symbols)
    assert built[:3] == (debug_id, arch, file_format)
    match = SymCache.from_bytes(built[3]).lookup(0x1000)[0]
    assert match.symbol.removesuffix("()") == "helper"
    assert match.full_path and match.full_path.endswith("helper.c")
    assert match.line == 1
