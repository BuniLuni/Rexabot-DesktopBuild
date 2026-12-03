# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

datas = [('assets', 'assets')]
binaries = []
hiddenimports = ['tools', 'tools_plus', 'tools_extra', 'agent', 'avatar', 'personalities', 'settings', 'settings_window', 'speech', 'widgets', 'chatter', 'quickchat', 'theme', 'home', 'hotkeys', 'mic', 'sounddevice', 'win32timezone', 'win32gui', 'win32con', 'win32api', 'win32clipboard', 'win32process', 'win32com', 'win32com.shell', 'pythoncom', 'keyring.backends.Windows', 'edge_tts', 'config', 'updater', 'rexanet', 'desktopfx', 'personality_editor', 'httpx', 'peeravatar', 'netcenter']
tmp_ret = collect_all('pywinauto')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('comtypes')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('_sounddevice_data')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]


a = Analysis(
    ['rexa.pyw'],
    pathex=['C:/Users/jcbar/Downloads/RexaDesktop-v1_5_5/RexaDesktop'],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Rexa',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='Rexa',
)
