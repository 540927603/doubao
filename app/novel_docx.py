# -*- coding: utf-8 -*-
"""纯本地 Word(.docx) 导出(2026-11-19, 零第三方依赖)。

docx = zip 包 + WordprocessingML; 手写最小骨架:
  [Content_Types].xml          类型清单
  _rels/.rels                  包关系
  word/document.xml            正文(标题页 + 逐章 标题/段落)
  word/_rels/document.xml.rels 样式关系
  word/styles.xml              Title/Heading1/Normal 三样式(中文字体宋体/黑体)
JingpinAI 用渲染进程 jszip 干同一件事; 我们在 Python 端 zipfile 直出,
产物落到 downloads/novel/<书名>.docx, 双击 Word/WPS 即开。
"""
import os
import re
import zipfile
from xml.sax.saxutils import escape

from . import paths


def _xml_text(t: str) -> str:
    return escape(str(t or ''), {'"': '&quot;'})


def _paragraph(text: str, style: str = '') -> str:
    """一个 <w:p>; 空文本按空段落。样式引用 pStyle。"""
    pstyle = '<w:pStyle w:val="%s"/>' % style if style else ''
    body = ''
    if text:
        # 保留用户换行: 每个硬换行一个 <w:br/>
        runs = _xml_text(text).replace('\r\n', '\n').replace('\r', '\n')
        parts = runs.split('\n')
        chunks = []
        for i, seg in enumerate(parts):
            if i:
                chunks.append('<w:br/>')
            if seg:
                chunks.append('<w:t xml:space="preserve">%s</w:t>' % seg)
        body = '<w:r>%s</w:r>' % ''.join(chunks) if chunks else ''
    return '<w:p>%s%s</w:p>' % (pstyle, body)


def _content_types() -> str:
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
            '</Types>')


def _root_rels() -> str:
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            '</Relationships>')


def _doc_rels() -> str:
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
            '</Relationships>')


def _styles() -> str:
    """Title(黑体 22pt)/Heading1(黑体 16pt)/Normal(宋体 12pt, 1.5 倍行距)。"""
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:style w:type="paragraph" w:styleId="Title" w:default="0">'
            '<w:name w:val="Title"/><w:basedOn w:val="Normal"/>'
            '<w:pPr><w:jc w:val="center"/><w:spacing w:before="240" w:after="360"/></w:pPr>'
            '<w:rPr><w:rFonts w:ascii="SimHei" w:eastAsia="SimHei" w:hAnsi="SimHei"/>'
            '<w:b/><w:sz w:val="44"/></w:rPr></w:style>'
            '<w:style w:type="paragraph" w:styleId="Heading1" w:default="0">'
            '<w:name w:val="heading 1"/><w:basedOn w:val="Normal"/>'
            '<w:pPr><w:spacing w:before="360" w:after="180"/></w:pPr>'
            '<w:rPr><w:rFonts w:ascii="SimHei" w:eastAsia="SimHei" w:hAnsi="SimHei"/>'
            '<w:b/><w:sz w:val="32"/></w:rPr></w:style>'
            '<w:style w:type="paragraph" w:styleId="Normal" w:default="1">'
            '<w:name w:val="Normal"/>'
            '<w:pPr><w:spacing w:line="360" w:lineRule="auto"/></w:pPr>'
            '<w:rPr><w:rFonts w:ascii="SimSun" w:eastAsia="SimSun" w:hAnsi="SimSun"/>'
            '<w:sz w:val="24"/></w:rPr></w:style>'
            '</w:styles>')


def _document(title: str, novel: dict, chapters: list) -> str:
    body = [_paragraph(title, 'Title')]
    # 信息页: 七要素摘要
    info = []
    for k, label in (('genre', '题材'), ('protagonist', '主角'),
                     ('personality', '主角性格'), ('worldview', '世界观'),
                     ('conflict', '核心冲突'), ('style_pref', '文风')):
        v = str(novel.get(k) or '').strip()
        if v:
            info.append('%s：%s' % (label, v))
    if info:
        body.append(_paragraph('\n'.join(info)))
        body.append(_paragraph('共 %d 章' % len(chapters)))
        body.append(_paragraph(''))
    for ch in chapters:
        head = '第%s章 %s' % (ch.get('no') or '', ch.get('title') or '')
        body.append(_paragraph(head.strip(), 'Heading1'))
        content = str(ch.get('content') or '').strip()
        # 正文按空行分段(豆包长文一般是 \n\n 分段; 单 \n 也接受)
        for seg in re.split(r'\n\s*\n', content):
            seg = seg.strip()
            if seg:
                body.append(_paragraph(seg))
        body.append(_paragraph(''))
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body>%s<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
            '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/>'
            '</w:sectPr></w:body></w:document>' % ''.join(body))


def _safe_name(name: str) -> str:
    # 2026-12-03: 走共享的 win_safe_name(额外挡 Windows 保留设备名)
    return paths.win_safe_name(name, default='novel')


def export(out_dir: str, title: str, novel: dict, chapters: list) -> str:
    """写出 <out_dir>/<书名>.docx(同名自动加序号), 返回绝对路径。"""
    base = _safe_name(title)
    path = os.path.join(out_dir, base + '.docx')
    n = 1
    while os.path.exists(path):
        n += 1
        path = os.path.join(out_dir, '%s(%d).docx' % (base, n))
    doc = _document(title, novel, chapters)
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml', _content_types())
        z.writestr('_rels/.rels', _root_rels())
        z.writestr('word/document.xml', doc)
        z.writestr('word/_rels/document.xml.rels', _doc_rels())
        z.writestr('word/styles.xml', _styles())
    return path
