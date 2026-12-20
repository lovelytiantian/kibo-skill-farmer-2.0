# Uninstaller EXE: remove the private Python runtime and pip packages.
from exe_bundle import datas

analysis = Analysis(
    ['uninstall.py'],
    datas=datas(),
)
exe = EXE(
    PYZ(analysis.pure), analysis.scripts, analysis.binaries, analysis.datas, [],
    name='用完后请双击卸载运行环境', console=False, upx=False, uac_admin=True,
)
