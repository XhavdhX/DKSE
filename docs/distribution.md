# DKSE 0.2.1 构建和分发

DKSE 采用 [Apache-2.0](../LICENSE)。安装目录中保留 LICENSE.txt 和 THIRD_PARTY_NOTICES.txt。wheel 的 dist-info/licenses 目录及各源码包内附同一份许可和第三方声明。该许可仅适用于 DKSE 自身，第三方库和上游源码保留原许可证。

## Windows x64 构建

本次候选包使用 CPython 3.12.8 x64 和 Qt 6.10.1。版本锁定用于匹配已核对的二进制文件与许可清单。普通源码开发的 Python 版本范围见 [README](../README.md)。

在项目根目录的 PowerShell 中运行以下命令。

```powershell
python -m venv build/pack-env
.\build\pack-env\Scripts\python.exe -m pip install --only-binary=:all: -r tools/windows/requirements.txt
.\build\pack-env\Scripts\python.exe -B -m unittest discover -s tests -v
.\build\pack-env\Scripts\python.exe -B tools/windows/build_windows.py
```

首次构建从 Qt 官方下载站和 Python 官方源码仓库取得对应源码及许可文本，存放在 `build/sources`。构建脚本会校验 SHA-256，校验通过后可复用本地副本。升级 Python、Qt 或构建工具时，应同时更新版本、来源、摘要与声明并重新核对产物。

## 候选文件

输出目录为 `dist/DKSE-0.2.1-candidate/`。构建脚本按维护文件清单生成源码快照，从同一快照构建 wheel 和 sdist，并在复制前执行发行包测试。两个 Python 包也会同步至 dist 根目录。单独运行发行测试时使用构建环境执行 `python -B tests/test_release.py -v`。

| 文件 | 内容 |
| --- | --- |
| `DKSE-0.2.1-windows-x64.msi` | 当前用户的 Windows 桌面安装包，默认安装在 `%LOCALAPPDATA%\Programs\DKSE`。不修改 PATH。 |
| `DKSE-0.2.1-source.zip` | 可独立使用的项目源码、图标、测试、设计说明、构建脚本和第三方声明。 |
| `DKSE-0.2.1-Qt-sources.zip` | 对应的 Qt Base、PySide 和 Shiboken 官方源码及摘要。 |
| `dkse-0.2.1.tar.gz` | Python 源码发行包。 |
| `dkse-0.2.1-py3-none-any.whl` | Python wheel，桌面组件可选。 |
| `LICENSE.txt` | DKSE 的 Apache-2.0 许可全文。 |
| `THIRD_PARTY_NOTICES.txt` | 组件、版权、许可、对应源码和替换库的方法。也可从安装后的开始菜单打开。 |
| `SHA256SUMS.txt` | 上述文件的 SHA-256 摘要。可用 `Get-FileHash` 对照。 |

## 分发范围

- 项目代码、v0.1 界面移植和最终应用图标属于本项目的发布范围。图标基于本项目生成的分段式 D 概念稿。字体来自用户系统。历史截图、概念稿、绝对路径快捷方式、备份、索引与开发环境不进入发行包。
- `psutil` 和 `dua-cli` 是设计调研资料。项目没有导入这些库，也没有打包它们的程序。Qt 和 Python 文档链接供查阅。
- 源码和 Python wheel 只声明可选桌面依赖。Windows 版实际分发 CPython、cx_Freeze 启动代码、freeze-core、Qt Core、GUI、Widgets、Windows 平台插件、ICO 插件、PySide6 和 Shiboken6。完整清单和许可位置见[第三方声明](../THIRD_PARTY_NOTICES.md)。
- Qt 组件按 LGPLv3 路径分发。DLL、插件和绑定都是独立文件，位于 `lib/PySide6` 和 `lib/shiboken6`。安装目录的 `licenses` 中保留 GPLv3、LGPLv3 全文和组件署名。可在可写副本中换用兼容版本，运行程序调试修改。

## 安装、升级与卸载

- 目标系统按 [Qt 6.10 Windows 支持矩阵](https://doc.qt.io/qt-6.10/windows.html) 选取。首次安装和升级前，MSI 在系统 64 位目录检查 MSVCP140、MSVCP140_1、MSVCP140_2、VCRUNTIME140、VCRUNTIME140_1 五个 DLL。检查只确认文件存在。若文件过旧或损坏，请安装或修复[微软官方 x64 运行库](https://aka.ms/vc14/vc_redist.x64.exe)。Python 启动前的加载失败由 Windows 报告。
- 版本升级沿用 UpgradeCode。按 [ICE61](https://learn.microsoft.com/en-us/windows/win32/msi/ice61) 仅移除严格更低的版本，同版其他构建和更高版本只检测并阻止覆盖。已安装的同一产品仍可修复或卸载。试装过其他 0.2.1 候选包时，请先卸载同版本的旧候选。旧安装包的既有行为无法追溯修改。
- 从 Windows 已安装的应用中卸载。用户语言与引导偏好保留在 `%APPDATA%\DKSE\DKSE.ini`。卸载后可按需手动移除。

## 正式发布前

1. 核对源文件清单、五个包内的许可和声明、MSI 解包内容与 SHA256SUMS.txt 中的七项摘要。只分发清单内的文件及校验清单。未签名的 MSI 可能触发 SmartScreen 提示，校验值应通过可信渠道提供。
2. 在同一发布页同时提供 MSI、匹配的 Qt 源码附件和第三方声明，保持源码与二进制同等可访问。保留用户替换库和调试修改的权利。参见 [Qt 官方 LGPL 分发说明](https://www.qt.io/development/open-source-lgpl-obligations) 以及安装包所附 LGPLv3 第 4 节和 GPLv3 第 6 节。
3. 在干净的 Windows x64 环境验证安装、启动、更新和卸载，核对 Visual C++ 运行库依赖。候选包未签名。若对安装包签名，应在签名后重新生成校验值。

构建参考包括 [Qt 6.10 许可说明](https://doc.qt.io/qt-6.10/licensing.html)、[Qt for Python 致谢](https://doc.qt.io/qtforpython-6.10/licenses.html)、[Python 3.12 许可](https://docs.python.org/3.12/license.html) 和 [cx_Freeze 的 MSI 文档](https://cx-freeze.readthedocs.io/en/stable/bdist_msi.html)。
