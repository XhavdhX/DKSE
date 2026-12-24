"""Build a local Windows x64 release in a fresh staging directory."""
import contextlib
from importlib import metadata
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import tomllib
from unittest.mock import patch
import zipfile

from cx_Freeze import Executable, bdist_msi, build_exe, setup
from msilib import add_data

from notices import collect_notices, prepare_sources

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
NAME = f"DKSE-{VERSION}"
ICON = ROOT / "dkse/dkse.ico"
OUTPUT = ROOT / "dist" / f"{NAME}-candidate"
SOURCES = ROOT / "build/sources"
VC_DLLS = ("msvcp140", "msvcp140_1", "msvcp140_2", "vcruntime140", "vcruntime140_1")

# Copy the unmodified Python bindings, shared libraries and plugins as regular
# files. Avoid collecting the unrelated Qt modules found in the same wheel.
QT_FILES = {
    "PySide6-Essentials": (
        "PySide6/__init__.py", "PySide6/pyside6.abi3.dll",
        "PySide6/QtCore.pyd", "PySide6/QtGui.pyd", "PySide6/QtWidgets.pyd",
        "PySide6/Qt6Core.dll", "PySide6/Qt6Gui.dll", "PySide6/Qt6Widgets.dll",
        "PySide6/plugins/platforms/qwindows.dll",
        "PySide6/plugins/imageformats/qico.dll",
    ),
    "shiboken6": (
        "shiboken6/__init__.py", "shiboken6/Shiboken.pyd",
        "shiboken6/shiboken6.abi3.dll",
    ),
}


class Installer(bdist_msi):
    def _execute(self, sql):
        view = self.db.OpenView(sql)
        try:
            view.Execute(None)
        finally:
            view.Close()

    def add_config(self):
        super().add_config()
        # cx_Freeze 8.8 schedules this dialog even when no EULA was supplied.
        if not self.license_file:
            self._execute("DELETE FROM InstallUISequence WHERE Action='LicenseAgreementDlg'")

        # Search the 64-bit system directory only. A registry entry alone
        # can survive a damaged runtime or represent an older installation.
        required = [dll.upper() for dll in VC_DLLS]
        add_data(self.db, "Signature", [
            (dll, dll + ".dll", None, None, None, None, None, None, None) for dll in VC_DLLS
        ])
        add_data(self.db, "DrLocator", [(dll, None, "[System64Folder]", 0) for dll in VC_DLLS])
        add_data(self.db, "AppSearch", list(zip(required, VC_DLLS)))
        add_data(self.db, "LaunchCondition", [
            ("Installed OR NOT SAMEORNEWER",
             "The same or a newer version of DKSE is installed. Use its installer for maintenance."),
            ("Installed OR (" + " AND ".join(required) + ")",
             "Install or repair Microsoft Visual C++ Redistributable x64, then retry. "
             "https://aka.ms/vc14/vc_redist.x64.exe"),
        ])
        secure = ";".join(["TARGETDIR", "REINSTALLMODE", "REMOVEOLDVERSION", "SAMEORNEWER", *required])
        self._execute(f"UPDATE Property SET Value='{secure}' WHERE Property='SecureCustomProperties'")
        # Run checks after FindRelatedProducts (200) and AppSearch (400)
        # even for silent installs. Include old-product removal in rollback.
        for table in ("InstallUISequence", "InstallExecuteSequence"):
            self._execute(f"UPDATE {table} SET Sequence=450 WHERE Action='LaunchConditions'")
        self._execute("UPDATE InstallExecuteSequence SET Sequence=1510 WHERE Action='RemoveExistingProducts'")

    def add_upgrade_config(self, sversion):
        # Only strictly older products may be removed (ICE61). An identical
        # ProductCode uses the normal Windows Installer maintenance path.
        add_data(self.db, "Upgrade", [
            (self.upgrade_code, None, sversion, None, 1, None, "REMOVEOLDVERSION"),
            (self.upgrade_code, sversion, None, None, 0x100 | 0x002, None, "SAMEORNEWER"),
        ])


def check_frozen_paths(app):
    # Inspect the uncompressed code, including the launcher inside library.zip.
    markers = [str(path).lower().encode() for path in (ROOT, Path.home(), Path(sys.base_prefix))]

    def check(name, data):
        lower = data.lower()
        if any(marker in lower for marker in markers):
            raise ValueError(f"Local path in {name}")

    for path in (app / "lib").rglob("*.pyc"):
        check(path.name, path.read_bytes())
    with zipfile.ZipFile(app / "lib/library.zip") as archive:
        for name in archive.namelist():
            check(name, archive.read(name))


class BuildDesktop(build_exe):
    def run(self):
        # cx_Freeze otherwise embeds the developer's computer name.
        with patch("cx_Freeze.module.socket.gethostname", return_value="build"):
            super().run()
        app = Path(self.build_exe)
        check_frozen_paths(app)
        for package, files in QT_FILES.items():
            wheel = metadata.distribution(package)
            for name in files:
                dest = app / "lib" / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(wheel.locate_file(name), dest)
        shutil.copyfile(Path(sys.base_prefix) / "python3.dll", app / "python3.dll")
        shutil.copyfile(ICON, app / "lib/dkse/dkse.ico")
        collect_notices(ROOT, SOURCES, app, NAME)
        shutil.copyfile(app / "LICENSE.txt", "dist/LICENSE.txt")
        shutil.copyfile(app / "THIRD_PARTY_NOTICES.txt", "dist/THIRD_PARTY_NOTICES.txt")


def build_installer(stage):
    # Run outside the checkout so setuptools cannot pick up unrelated files,
    # the local shortcut or a developer's Python environment as project data.
    sys.path.insert(0, str(ROOT))
    # cx_Freeze uses repr(Executable) in MSI component identifiers.
    shutil.copyfile(HERE / "launcher.py", stage / "launcher.py")
    with contextlib.chdir(stage):
        setup(
            name="DKSE", version=VERSION, author="DKSE contributors",
            description="DKSE - Disk Space Explorer",
            packages=[], script_args=["bdist_msi"],
            cmdclass={"build_exe": BuildDesktop, "bdist_msi": Installer},
            executables=[Executable(
                "launcher.py", base="gui", target_name="DKSE.exe", icon=ICON,
                shortcut_name="DKSE", shortcut_dir="DKSEMenu",
            )],
            options={
                "build_exe": {
                    "includes": ["inspect", "typing", "base64", "zipfile", "logging"],
                    "excludes": ["PySide6", "shiboken6", "tkinter", "unittest", "pydoc",
                                 "setuptools", "pip", "ssl", "_ssl", "_hashlib", "sqlite3"],
                    "zip_include_packages": ["*"], "zip_exclude_packages": ["dkse"],
                    # The relative launcher is compiled with an absolute co_filename.
                    "replace_paths": [(str(stage), ""), ("*", "")], "silent": 1,
                    "include_msvcr": False,
                },
                "bdist_msi": {
                    "output_name": f"{NAME}-windows-x64.msi",
                    "upgrade_code": "{90B5D307-D4B7-410E-98E6-A50BFA413437}",
                    "all_users": False, "add_to_path": False,
                    "initial_target_dir": r"[LocalAppDataFolder]Programs\DKSE",
                    "install_icon": str(ICON),
                    "directories": [("ProgramMenuFolder", "TARGETDIR", "."),
                                    ("DKSEMenu", "ProgramMenuFolder", "DKSE")],
                    "data": {"Shortcut": [
                        ("Notices", "DKSEMenu", "Third-party notices", "TARGETDIR",
                         "[TARGETDIR]THIRD_PARTY_NOTICES.txt", None, None, None,
                         None, None, None, "TARGETDIR"),
                    ]},
                },
            },
        )


def source_snapshot(out):
    # Only release maintained sources, tests, documentation and the final icon.
    files = (
        "README.md", "pyproject.toml", "MANIFEST.in", "launch.cmd", ".gitignore", ".gitattributes",
        "THIRD_PARTY_NOTICES.md", "LICENSE", "dkse/dkse.ico",
        "dkse/__init__.py", "dkse/__main__.py", "dkse/desktop.py", "dkse/drives.py",
        "dkse/explorer.py", "dkse/gui.py", "dkse/i18n.py", "dkse/job.py", "dkse/models.py",
        "dkse/paths.py", "dkse/presentation.py", "dkse/scanner.py", "dkse/theme.py", "dkse/win_storage.py",
        "docs/backend-design.md", "docs/frontend-design.md", "docs/distribution.md",
        "tests/test_backend.py", "tests/test_desktop.py", "tests/test_drives.py",
        "tests/test_explorer.py", "tests/test_release.py",
        "tools/windows/build_windows.py", "tools/windows/launcher.py", "tools/windows/notices.py",
        "tools/windows/requirements.txt",
    )
    snapshot = out.parent / NAME
    with zipfile.ZipFile(out / f"{NAME}-source.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(files):
            file = ROOT / name
            if file.resolve(strict=True) != file:
                raise ValueError(f"Unexpected source link: {name}")
            dest = snapshot / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, dest)
            archive.write(dest, f"{NAME}/{name}")
    # Use the very same source selection, without local egg-info or build caches.
    subprocess.run([
        sys.executable, "-B", "-c",
        "import sys, setuptools.build_meta as backend\n"
        "out = sys.argv[1]\nbackend.build_sdist(out)\nbackend.build_wheel(out)",
        str(out),
    ], cwd=snapshot, check=True)


def main():
    if sysconfig.get_platform() != "win-amd64" or sys.version_info[:3] != (3, 12, 8):
        raise SystemExit("This release uses Windows x64 and CPython 3.12.8. Review licenses before changing it.")
    for line in (HERE / "requirements.txt").read_text("utf-8").splitlines():
        name, expected = line.split("==")
        if metadata.version(name) != expected:
            raise SystemExit(f"Expected {name} {expected}")
    prepare_sources(SOURCES)
    with tempfile.TemporaryDirectory(dir=ROOT / "build", prefix="msi-") as folder:
        stage = Path(folder)
        build_installer(stage)
        out = stage / "dist"
        source_snapshot(out)
        checksums = []
        for file in sorted(out.iterdir()):
            with file.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            checksums.append(f"{digest}  {file.name}\n")
        (out / "SHA256SUMS.txt").write_text("".join(checksums), encoding="utf-8")
        subprocess.run([sys.executable, "-B", str(ROOT / "tests/test_release.py"), "-v"],
                       env={**os.environ, "DKSE_RELEASE_DIR": str(out)}, check=True)
        OUTPUT.mkdir(parents=True, exist_ok=True)
        for file in out.iterdir():
            shutil.copyfile(file, OUTPUT / file.name)
            if file.name.endswith((".whl", ".tar.gz")):
                shutil.copyfile(file, OUTPUT.parent / file.name)
            print(file.name, file.stat().st_size)


if __name__ == "__main__":
    main()
