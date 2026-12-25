# -*- coding: utf-8 -*-
# PyInstaller 版本资源(中文): 资源管理器属性 / 右键详情 / UAC 展示用。
#
# 重要: PyInstaller 以 eval(整份文件) 反序列化 —— 本文件必须是【单个表达式】,
#       只能写 # 注释, 不能写 docstring / import / 赋值, 否则 SyntaxError 构建失败。
# 注意: build_exe.py 以 --version-file 引用; 与 setup.iss 的 AppVersion 同步维护。
# Translation 用 2052(简体中文) + 1200(Unicode), 字符表 080404b0。
VSVersionInfo(
    ffi=FixedFileInfo(
        filevers=(1, 0, 0, 0),
        prodvers=(1, 0, 0, 0),
        mask=0x3F,
        flags=0x0,
        OS=0x40004,
        fileType=0x1,
        subtype=0x0,
        date=(0, 0),
    ),
    kids=[
        StringFileInfo([
            StringTable('080404b0', [
                StringStruct('CompanyName', 'doubaoClient'),
                StringStruct('FileDescription', 'AI工作台'),
                StringStruct('FileVersion', '1.0.0.0'),
                StringStruct('InternalName', 'doubaoClient'),
                StringStruct('LegalCopyright', 'Copyright (C) 2026'),
                StringStruct('OriginalFilename', 'doubaoClient.exe'),
                StringStruct('ProductName', 'AI工作台'),
                StringStruct('ProductVersion', '1.0.0.0'),
            ])
        ]),
        VarFileInfo([VarStruct('Translation', [2052, 1200])]),
    ]
)
