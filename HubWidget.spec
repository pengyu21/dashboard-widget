# -*- mode: python ; coding: utf-8 -*-
# 안 쓰는 Qt 부품을 빼서 exe 크기와 램을 줄인다
import re

a = Analysis(['hub_widget.py'], excludes=['tkinter', 'unittest', 'pydoc', 'sqlite3', 'lzma', 'bz2',
                                          'PySide6.QtQml', 'PySide6.QtQuick', 'PySide6.QtOpenGL'])
DROP = re.compile(r'opengl32sw|d3dcompiler|Qt6(Pdf|Qml|Quick|OpenGL|VirtualKeyboard|Svg)|translations|'
                  r'platforminputcontexts|generic|qminimal|qoffscreen|qdirect2d|'
                  r'imageformats|iconengines|networkinformation', re.I)
a.binaries = [b for b in a.binaries if not DROP.search(b[0])]
a.datas = [d for d in a.datas if not DROP.search(d[0])]
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name='HubWidget', console=False, upx=False, icon='app.ico')
