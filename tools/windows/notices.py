"""Collect unmodified license texts and corresponding source for Windows."""
import hashlib
from importlib import metadata
import json
from pathlib import Path
import posixpath
import shutil
import sys
import tarfile
from urllib.request import urlopen
import zipfile


ARCHIVES = {
    "qtbase-everywhere-src-6.10.1.tar.xz":
        "5a6226f7e23db51fdc3223121eba53f3f5447cf0cc4d6cb82a3a2df7a65d265d",
    "pyside-setup-everywhere-src-6.10.1.tar.xz":
        "fd54f40853d61dfd845dbb40d4f89fbd63df5ed341b3d9a2c77bb5c947a0a838",
}

PYTHON_TEXTS = {
    "cpython-license.rst": (
        "https://raw.githubusercontent.com/python/cpython/v3.12.8/Doc/license.rst",
        "bad93f2d7f71f6729b12cf0080951ace371acaf5e3fd6835118d53cd4bfd9120",
    ),
    "expat-COPYING.txt": (
        "https://raw.githubusercontent.com/python/cpython/v3.12.8/Modules/expat/COPYING",
        "122f2c27000472a201d337b9b31f7eb2b52d091b02857061a8880371612d9534",
    ),
    "xz-COPYING.txt": (
        "https://raw.githubusercontent.com/python/cpython-source-deps/xz-5.2.5/COPYING",
        "bcb02973ef6e87ea73d331b3a80df7748407f17efdb784b61b47e0e610d3bb5c",
    ),
    "zlib-LICENSE.txt": (
        "https://raw.githubusercontent.com/python/cpython-source-deps/zlib-1.3.1/LICENSE",
        "845efc77857d485d91fb3e0b884aaa929368c717ae8186b66fe1ed2495753243",
    ),
}


def prepare_sources(directory):
    directory.mkdir(parents=True, exist_ok=True)
    sources = PYTHON_TEXTS.copy()
    for file, digest in ARCHIVES.items():
        folder = ("qt/6.10/6.10.1/submodules" if file.startswith("qtbase-")
                  else "QtForPython/pyside6/PySide6-6.10.1-src")
        sources[file] = (f"https://download.qt.io/official_releases/{folder}/{file}", digest)
    for file, (url, expected) in sources.items():
        path = directory / file
        if not path.exists():
            with urlopen(url, timeout=90) as response:
                data = response.read()
            if hashlib.sha256(data).hexdigest() != expected:
                raise ValueError(f"Download checksum mismatch: {url}")
            path.write_bytes(data)
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError(f"Cached checksum mismatch: {path}")


def archive_notices(source, licenses):
    # Read text members only. No source tree is unpacked or executed.
    texts = {}
    with tarfile.open(source, "r|xz") as archive:
        for entry in archive:
            path = entry.name.partition("/")[2]
            filename = posixpath.basename(path).lower()
            if entry.isfile() and (
                path.startswith("LICENSES/") or "licen" in filename
                or filename.startswith(("copy", "psf-"))
                or filename in {"qt_attribution.json", "bufferprocs_py37.h", "ftl.txt"}
            ):
                texts[path] = archive.extractfile(entry).read()
    for license_id in ("LGPL-3.0-only", "GPL-3.0-only"):
        file = licenses / (license_id + ".txt")
        original = texts["LICENSES/" + file.name]
        if file.exists() and file.read_bytes() != original:
            raise ValueError(f"Conflicting license text in {source.name}")
        file.write_bytes(original)

    # Keep upstream notices for each relevant module, including optional
    # platform-specific components even when they are not used on Windows.
    lines = [source.name, "Upstream module notices, including optional components."]
    referenced = set()
    for path, data in sorted(texts.items()):
        if not path.endswith("/qt_attribution.json"):
            continue
        records = json.loads(data, strict=False)
        for item in records if isinstance(records, list) else [records]:
            if path.startswith("examples/") or item["QDocModule"] not in {
                "qtcore", "qtgui", "qtwidgets", "QtForPython",
            }:
                continue
            lines.extend(["", item["Name"], path, item["License"]])
            copyright_text = item.get("Copyright", [])
            lines.extend([copyright_text] if isinstance(copyright_text, str) else copyright_text)
            files = list(item.get("LicenseFiles", []))
            for key in ("LicenseFile", "CopyrightFile"):
                if item.get(key):
                    files.append(item[key])
            for file in files:
                referenced.add(posixpath.normpath(posixpath.join(posixpath.dirname(path), file)))
            if not files:
                referenced.add("LICENSES/" + item["LicenseId"] + ".txt")
    if source.name.startswith("qtbase-"):
        referenced.add("src/3rdparty/freetype/docs/FTL.TXT")
        lines.extend(["", "This software uses the FreeType Project (https://freetype.org/).",
                      "This software is based in part on the work of the Independent JPEG Group."])
    for file in sorted(referenced):
        lines.extend(["", file, texts[file].decode("utf-8-sig")])
    name = source.name.split("-")[0] + "-attributions.txt"
    (licenses / name).write_text("\n".join(lines), encoding="utf-8")


def collect_notices(root, sources, app, name):
    shutil.copyfile(root / "LICENSE", app / "LICENSE.txt")
    licenses = app / "licenses"
    licenses.mkdir(exist_ok=True)
    notice = (root / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    (app / "THIRD_PARTY_NOTICES.txt").write_text(notice, encoding="utf-8-sig")
    shutil.copyfile(Path(sys.base_prefix) / "LICENSE.txt", licenses / "Python.txt")
    for filename in PYTHON_TEXTS:
        shutil.copyfile(sources / filename, licenses / filename)
    for package, filename, dest in [
        ("cx-Freeze", "LICENSE.md", "cx-Freeze.md"),
        ("freeze-core", "LICENSE", "freeze-core.txt"),
    ]:
        wheel = metadata.distribution(package)
        file = next(p for p in wheel.files if str(p).endswith(".dist-info/licenses/" + filename))
        shutil.copyfile(wheel.locate_file(file), licenses / dest)

    out = Path("dist")
    out.mkdir(exist_ok=True)
    with zipfile.ZipFile(out / f"{name}-Qt-sources.zip", "w") as archive:
        for filename in ARCHIVES:
            path = sources / filename
            archive_notices(path, licenses)
            archive.write(path, filename)
        archive.writestr("SHA256SUMS.txt", "".join(f"{v}  {k}\n" for k, v in ARCHIVES.items()))
        archive.writestr("THIRD_PARTY_NOTICES.md", notice)
        archive.write(root / "LICENSE", "LICENSE")
