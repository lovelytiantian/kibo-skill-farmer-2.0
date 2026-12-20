# Installer EXE: download and prepare the private Python runtime.
from exe_bundle import datas

analysis = Analysis(
    ['app.py'],
    datas=datas(),
)
exe = EXE(
    PYZ(analysis.pure), analysis.scripts, analysis.binaries, analysis.datas, [],
    name='第一次运行前请双击安装运行环境', console=False, upx=False, uac_admin=True,
)
