"""PyInstaller recipe for the windowed Clustriva Windows release."""
import os


root = os.path.abspath(os.path.join(SPECPATH, '..'))
version_file = os.environ.get('CLUSTRIVA_VERSION_FILE')
if not version_file:
    raise RuntimeError('CLUSTRIVA_VERSION_FILE must point to generated Windows version metadata')

analysis = Analysis(
    [os.path.join(root, 'Clustriva.pyw')],
    pathex=[root],
    binaries=[],
    datas=[
        (os.path.join(root, 'src', 'public', 'index.html'), os.path.join('src', 'public')),
        (os.path.join(root, 'src', 'public', 'js', 'features.js'), os.path.join('src', 'public', 'js')),
        (os.path.join(root, 'src', 'public', 'css', 'features.css'), os.path.join('src', 'public', 'css')),
        (os.path.join(root, 'src', 'assets', 'extension_registry_v0.5.json'), os.path.join('src', 'assets')),
    ],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # Libraries that may be installed on a build machine but are never used by Clustriva.
    excludes=["numpy", "cryptography", "gevent", "zope", "greenlet", "psutil", "markupsafe", "charset_normalizer"],
    noarchive=False,
)
pyz = PYZ(analysis.pure)

# Shown by the bootloader as soon as the user opens the app, before Python has started.
splash = Splash(
    os.path.join(root, 'Assets', 'splash.png'),
    binaries=analysis.binaries,
    datas=analysis.datas,
    text_pos=None,
)

exe = EXE(
    pyz,
    splash,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name='Clustriva',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    icon=os.path.join(root, 'packaging', 'Clustriva.ico'),
    version=version_file,
)

bundle = COLLECT(
    exe,
    splash.binaries,
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='Clustriva',
)
