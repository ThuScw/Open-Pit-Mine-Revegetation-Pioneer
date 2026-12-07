"""Build the 2.1 Windows package from version-controlled project inputs."""
import hashlib
from pathlib import Path
import subprocess
import zipfile

APP = Path(__file__).resolve().parents[1]
REPO = APP.parent
DEST = REPO / "交付"
PREFIX = "矿绿先锋2.1/"
MANIFEST = "文件校验清单.sha256"


def sha(file):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    tracked = subprocess.check_output(["git", "-c", f"safe.directory={REPO.as_posix()}",
                                      "ls-files", "-z", "--", APP.name], cwd=REPO)
    paths = [REPO / s for s in tracked.decode("utf8").split("\0") if s]
    files = {p.relative_to(APP).as_posix(): p for p in paths if p.name != MANIFEST}
    if "verify_v21.py" not in files or "web/xilutian.js" not in files:
        raise ValueError("请先将本次发布的工作台文件纳入版本控制。")
    lines = [f"{sha(files[name])}  {name}\n" for name in sorted(files)]
    (APP / MANIFEST).write_bytes("".join(lines).encode("utf8"))
    # Include public evidence beside the portable application. The research paper
    # has three source-checkout links which are relative to the repository root.
    evidence = REPO / "参考资料/抚顺矿坑生态修复工程-环境影响报告表.pdf"
    methods = REPO / "研究资料/20261207-2.1植被卫星方法与选型.md"
    paper = methods.read_text(encoding="utf8").replace("../矿绿先锋2.0/", "../").encode("utf8")
    extras = {f"docs/{evidence.name}": evidence.read_bytes(), f"docs/{methods.name}": paper}
    for name, content in extras.items():
        lines.append(f"{hashlib.sha256(content).hexdigest()}  {name}\n")
    extras[MANIFEST] = "".join(lines).encode("utf8")
    DEST.mkdir(exist_ok=True)
    package = DEST / "矿绿先锋2.1-Windows-x64.zip"
    temporary = package.with_suffix(".part")
    with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED, compresslevel=5) as archive:
        for name in sorted(files):
            archive.write(files[name], PREFIX + name)
        for name, value in extras.items():
            archive.writestr(PREFIX + name, value)
    with zipfile.ZipFile(temporary) as archive:
        if archive.testzip() is not None:
            raise ValueError("发布包 ZIP 校验失败")
    temporary.replace(package)
    checksum = sha(package)
    package.with_suffix(".sha256").write_bytes(f"{checksum}  {package.name}\n".encode("utf8"))
    print(package.name, package.stat().st_size, checksum)


if __name__ == "__main__":
    main()
