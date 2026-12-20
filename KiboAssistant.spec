# Main-window EXE: open the assistant with the already installed private runtime.
from exe_bundle import assistant_datas

analysis = Analysis(
    ['launch.py'],
    datas=assistant_datas(),
)
exe = EXE(
    PYZ(analysis.pure), analysis.scripts, analysis.binaries, analysis.datas, [],
    name='奇波助手', console=False, upx=False, uac_admin=True,
)
