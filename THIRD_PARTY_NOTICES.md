# Third-party notices

This file lists third-party software that the Windows build bundles, and software the app uses only when the user installs
it separately. Clustriva's own source code is licensed under GPL-2.0-or-later (see [LICENSE](LICENSE)).

## Bundled in the Windows portable folder and installer

| Component | Licence | Why |
|---|---|---|
| Python runtime (CPython) | PSF License | So users do not need Python |
| Tcl/Tk | Tcl/Tk License (BSD-style) | Start-up splash image and folder chooser |
| Pillow | MIT-CMU (HPND) | Picture similarity and EXIF dates |
| pywebview | BSD-3-Clause | The application window |
| pythonnet | MIT | Used by pywebview on Windows |
| clr-loader | MIT | Used by pythonnet |
| cffi | MIT | Used by clr-loader |
| pycparser | BSD-3-Clause | Used by cffi |
| bottle | MIT | Used by pywebview |
| proxy_tools | MIT | Used by pywebview |
| typing_extensions | PSF-2.0 | Used by pywebview |
| Microsoft Edge WebView2 loader and assemblies | Microsoft WebView2 SDK licence | Talks to the installed WebView2 Runtime |
| PyInstaller bootloader | GPL-2.0 with the PyInstaller bootloader exception | Starts the packaged application |

Versions are those installed in the virtual environment used to build the release.

## Not bundled

- **FFmpeg** (video joining and video length). Users install it themselves. Common Windows builds are GPL builds.
- **Chromaprint `fpcalc`** (LGPL-2.1). Used for the music comparison. Users install it themselves.
- **Microsoft Edge WebView2 Runtime**. Part of current Windows; otherwise installed from Microsoft.

If a future release bundles FFmpeg or `fpcalc`, this file must include their licence texts, source offers and version
information.

## Licence texts

Full texts are available from the upstream projects.
