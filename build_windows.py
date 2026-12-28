"""Build the Windows distribution from a source checkout."""
import hashlib
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parent
PACKAGE = ROOT / "context-handoff"


def main():
    target = ROOT / "outputs" / "Context-Handoff-Windows.zip"
    target.parent.mkdir(exist_ok=True)
    files = [ROOT / name for name in (
        "一键安装.cmd", "多Agent安装.cmd", "检查安装.cmd", "一键卸载.cmd",
        "README.md", "使用与验证.md",
    )]
    for folder in ("", "agents", "scripts", "tests"):
        files.extend(sorted(p for p in (PACKAGE / folder).iterdir()
                            if p.is_file() and p.suffix in {".py", ".yaml", ".md", ".cmd", ".ps1"}))
    temporary = target.with_suffix(".zip.tmp")
    with ZipFile(temporary, "w", compression=ZIP_DEFLATED) as archive:
        for path in files:
            archive.write(path, path.relative_to(ROOT).as_posix())
    with ZipFile(temporary) as archive:
        bad = archive.testzip()
        if bad:
            raise RuntimeError(f"CRC check failed for {bad}")
    temporary.replace(target)
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    target.with_suffix(".zip.sha256").write_bytes(f"{digest}  {target.name}\n".encode("ascii"))
    print(target, digest)


if __name__ == "__main__":
    main()
