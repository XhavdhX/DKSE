"""Release checks also run on the staging directory before copying to dist."""
from email.parser import BytesParser
import hashlib
import os
from pathlib import Path
import sys
import tarfile
import tomllib
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]
VERSION = PROJECT["version"]
NAME = f"DKSE-{VERSION}"
OUT = Path(os.environ.get("DKSE_RELEASE_DIR", ROOT / "dist" / f"{NAME}-candidate"))
LICENSE = (ROOT / "LICENSE").read_bytes()
NOTICES = (ROOT / "THIRD_PARTY_NOTICES.md").read_text("utf-8")
WHEEL = f"dkse-{VERSION}-py3-none-any.whl"
SDIST = f"dkse-{VERSION}.tar.gz"
MSI = f"{NAME}-windows-x64.msi"


class ProjectTests(unittest.TestCase):
    def test_license_and_declarations(self):
        self.assertEqual(hashlib.sha256(LICENSE).hexdigest(),
                         "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30")
        self.assertEqual(PROJECT["license"], "Apache-2.0")
        self.assertEqual(set(PROJECT["license-files"]), {"LICENSE", "THIRD_PARTY_NOTICES.md"})
        for name in ("README.md", "THIRD_PARTY_NOTICES.md", "docs/distribution.md"):
            self.assertIn("Apache-2.0", (ROOT / name).read_text("utf-8"))


@unittest.skipUnless(OUT.is_dir() or "DKSE_RELEASE_DIR" in os.environ, "Build release artifacts first")
class ReleaseTests(unittest.TestCase):
    def test_complete_checksums(self):
        lines = (OUT / "SHA256SUMS.txt").read_text("utf-8").splitlines()
        expected = {WHEEL, SDIST, MSI, f"{NAME}-source.zip", f"{NAME}-Qt-sources.zip",
                    "LICENSE.txt", "THIRD_PARTY_NOTICES.txt"}
        self.assertEqual({p.name for p in OUT.iterdir()}, expected | {"SHA256SUMS.txt"})
        self.assertEqual(len(lines), len(expected))
        for line in lines:
            digest, name = line.split("  ", 1)
            expected.remove(name)
            with (OUT / name).open("rb") as stream:
                self.assertEqual(digest, hashlib.file_digest(stream, "sha256").hexdigest(), name)
        self.assertEqual((OUT / "LICENSE.txt").read_bytes(), LICENSE)
        self.assertEqual((OUT / "THIRD_PARTY_NOTICES.txt").read_text("utf-8-sig"), NOTICES)

    def check_archive(self, files, prefix):
        self.assertEqual(files[prefix + "LICENSE"], LICENSE)
        self.assertEqual(files[prefix + "THIRD_PARTY_NOTICES.md"].decode().splitlines(), NOTICES.splitlines())
        for name in files:
            self.assertNotRegex(name.lower(), r"(^|/)(\.git|\.venv|\.backups|\.gitnexus|build|dist|assets|previews|third_party|__pycache__)/")
            self.assertNotRegex(name.lower(), r"\.(lnk|key|pem|pfx|exe|dll|pyc)$")

    def test_source_wheel_and_metadata(self):
        with zipfile.ZipFile(OUT / f"{NAME}-source.zip") as z:
            snapshot = {name: z.read(name) for name in z.namelist()}
        self.check_archive(snapshot, NAME + "/")
        info = f"dkse-{VERSION}.dist-info/"
        with zipfile.ZipFile(OUT / WHEEL) as z:
            wheel = {name: z.read(name) for name in z.namelist()}
        self.check_archive(wheel, info + "licenses/")
        with tarfile.open(OUT / SDIST) as tar:
            source = {entry.name: tar.extractfile(entry).read() for entry in tar if entry.isfile()}
        prefix = f"dkse-{VERSION}/"
        self.check_archive(source, prefix)
        for key, data in snapshot.items():
            name = key.removeprefix(NAME + "/")
            if "DKSE_RELEASE_DIR" in os.environ:
                self.assertEqual(data, (ROOT / name).read_bytes(), name)
            self.assertEqual(data, source[prefix + name], name)
            if name.startswith("dkse/"):
                self.assertEqual(data, wheel[name], name)
        for metadata in (wheel[info + "METADATA"], source[prefix + "PKG-INFO"]):
            headers = BytesParser().parsebytes(metadata)
            self.assertEqual(headers["License-Expression"], "Apache-2.0")
            self.assertEqual(set(headers.get_all("License-File")), set(PROJECT["license-files"]))

    def test_qt_source_and_attribution(self):
        with zipfile.ZipFile(OUT / f"{NAME}-Qt-sources.zip") as z:
            self.check_archive({name: z.read(name) for name in PROJECT["license-files"]}, "")
            lines = z.read("SHA256SUMS.txt").decode().splitlines()
            self.assertEqual(len(lines), 2)
            for line in lines:
                digest, name = line.split("  ", 1)
                with z.open(name) as stream:
                    self.assertEqual(digest, hashlib.file_digest(stream, "sha256").hexdigest())

    @unittest.skipUnless(sys.platform == "win32" and sys.version_info[:2] == (3, 12), "MSI build host")
    def test_installer(self):
        import msilib
        db = msilib.OpenDatabase(str(OUT / MSI), msilib.MSIDBOPEN_READONLY)

        def rows(table):
            view = db.OpenView(f"SELECT * FROM {table}")
            view.Execute(None)
            result = []
            while row := view.Fetch():
                result.append(tuple(row.GetString(i + 1) for i in range(row.GetFieldCount())))
            view.Close()
            return result

        properties = dict(rows("Property"))
        code = "{90B5D307-D4B7-410E-98E6-A50BFA413437}"
        self.assertEqual(properties["UpgradeCode"], code)
        self.assertEqual(properties["ProductVersion"], VERSION)
        self.assertEqual(properties["MSIINSTALLPERUSER"], "1")
        self.assertEqual(db.GetSummaryInformation(0).GetProperty(7), b"x64;1033")
        self.assertCountEqual(rows("Upgrade"), [
            (code, "", VERSION, "", "1", "", "REMOVEOLDVERSION"),
            (code, VERSION, "", "", "258", "", "SAMEORNEWER"),
        ])
        secure = set(properties["SecureCustomProperties"].split(";"))
        self.assertTrue({"REMOVEOLDVERSION", "SAMEORNEWER"} <= secure)
        dlls = {"msvcp140", "msvcp140_1", "msvcp140_2", "vcruntime140", "vcruntime140_1"}
        self.assertEqual({row[:2] for row in rows("Signature")}, {(d, d + ".dll") for d in dlls})
        self.assertEqual(set(rows("DrLocator")), {(d, "", "[System64Folder]", "0") for d in dlls})
        self.assertEqual(set(rows("AppSearch")), {(d.upper(), d) for d in dlls})
        conditions = dict(rows("LaunchCondition"))
        self.assertIn("Installed OR NOT SAMEORNEWER", conditions)
        runtime = next(c for c in conditions if "MSVCP140" in c)
        self.assertTrue(runtime.startswith("Installed OR (") and runtime.endswith(")"))
        self.assertEqual(set(runtime.removeprefix("Installed OR (")[:-1].split(" AND ")), {d.upper() for d in dlls})
        for table in ("InstallUISequence", "InstallExecuteSequence"):
            seq = {action: int(index) for action, _, index in rows(table)}
            self.assertLess(max(seq["FindRelatedProducts"], seq["AppSearch"]), seq["LaunchConditions"])
            next_action = "ExecuteAction" if table == "InstallUISequence" else "InstallValidate"
            self.assertLess(seq["LaunchConditions"], seq[next_action])
        self.assertTrue(seq["InstallInitialize"] < seq["RemoveExistingProducts"] < seq["ProcessComponents"])
        files = rows("File")
        self.assertIn(("LICENSE.txt", str(len(LICENSE))), [(r[0], r[3]) for r in files])
        names = {row[2].split("|")[-1] for row in files}
        self.assertTrue({"THIRD_PARTY_NOTICES.txt", "LGPL-3.0-only.txt", "GPL-3.0-only.txt",
                         "qtbase-attributions.txt", "pyside-attributions.txt", "Python.txt",
                         "cx-Freeze.md", "freeze-core.txt"} <= names)
        for row in files + rows("Component"):
            self.assertNotIn(msilib.make_id(str(ROOT)), str(row))
            if "launcher.py" in str(row):
                self.assertIn("script__launcher.py__", str(row))


if __name__ == "__main__":
    unittest.main()
