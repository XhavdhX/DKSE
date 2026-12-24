# DKSE 第三方软件声明 / Third-party notices

DKSE 自身采用 Apache-2.0 许可证，全文见 LICENSE（Windows 安装目录中为 LICENSE.txt）。
第三方组件和随附的上游源码各自保留原许可。
DKSE is licensed under Apache-2.0. See LICENSE or the installed LICENSE.txt.
Third-party components and their accompanying source retain their own licenses.

## Qt、PySide6 与 Shiboken6

Windows 版使用 LGPL 第 3 版授权的 Qt 6.10.1、PySide6 Essentials 6.10.1 和
Shiboken6 6.10.1。安装目录的 licenses 文件夹包含 LGPLv3、GPLv3 全文及第三方声明。
同一发布目录中的 Qt-sources 压缩包提供相应源码、构建文件和校验值。
用户可以修改和替换这些库，也可以为调试相关修改进行逆向工程。

The Windows build uses Qt Core, Qt GUI, Qt Widgets, the Windows platform
and ICO image plugins, PySide6 Essentials and Shiboken6, all version 6.10.1.
Copyright The Qt Company Ltd. and other contributors. The listed Qt libraries
and bindings are used under the GNU Lesser General Public License version 3.
The installed licenses directory includes LGPL-3.0-only.txt, GPL-3.0-only.txt,
and the upstream attribution notices. Other components retain their own terms.

The companion archive ending in -Qt-sources.zip in the same release contains
the corresponding original Qt Base and PySide source archives, including the
Shiboken sources and build files. These libraries are distributed unmodified.
Upstream sources are also available from the following locations.

- https://download.qt.io/official_releases/qt/6.10/6.10.1/submodules/qtbase-everywhere-src-6.10.1.tar.xz
- https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.10.1-src/pyside-setup-everywhere-src-6.10.1.tar.xz

You may modify and replace these libraries and reverse engineer the application
to debug such modifications. Close DKSE, copy the installed application folder
to a writable location, replace the relevant files under lib/PySide6 and
lib/shiboken6 with compatible Windows x64 builds, and run DKSE.exe from that
copy. Preserve the plugin directory layout and use compatible Python and Qt ABIs.

## Python and executable launcher

The Windows installation includes CPython and selected standard-library
modules under the Python Software Foundation license and associated terms.
The build uses cx_Freeze and freeze-core for the launcher and frozen Python
modules. Their original notices are in licenses/Python.txt,
licenses/cx-Freeze.md and licenses/freeze-core.txt. For CPython 3.12.8 and
incorporated libraries see licenses/cpython-license.rst, expat-COPYING.txt,
xz-COPYING.txt and zlib-LICENSE.txt in the same directory. The compression
module uses liblzma from XZ Utils. No XZ command-line tools are included.

The Microsoft Visual C++ runtime is a separate system prerequisite.
Official x64 installer available at https://aka.ms/vc14/vc_redist.x64.exe

## Project assets and references

DKSE 的界面沿用本项目 v0.1 的设计。应用图标由本项目的 AI 生成概念稿制成。
项目使用系统已安装的字体。设计文档中列出的 psutil 和 dua-cli 仅供调研参考。
源码发行包与 Python wheel 均通过依赖声明引用 PySide6，未内嵌 Qt 运行库。
