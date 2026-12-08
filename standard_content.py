"""Small, attribute-free rich-text format shared by the editor and exports."""
import io
import base64
import re
import zipfile
from html import escape
from html.parser import HTMLParser
import xml.etree.ElementTree as ET
import onlyoffice

TAGS = {'p', 'div', 'span', 'br', 'b', 'strong', 'i', 'em', 'u', 's', 'sup', 'sub', 'ul', 'ol', 'li', 'table', 'thead', 'tbody', 'tr', 'th', 'td', 'blockquote', 'img'}
BLOCKS = {'p', 'div', 'li', 'tr', 'blockquote'}


def from_text(text):
    return ''.join('<p>' + escape(line) + '</p>' for line in text.split('\n'))


def png_data(source):
    if not source.startswith('data:image/png;base64,'):
        raise ValueError('正文图片仅支持 PNG，请先转换格式')
    try:
        data=base64.b64decode(source.split(',',1)[1],validate=True)
    except (ValueError, TypeError):
        raise ValueError('图片编码无效')
    if len(data)>256*1024 or not data.startswith(b'\x89PNG\r\n\x1a\n') or len(data)<24 or data[12:16]!=b'IHDR':
        raise ValueError('请使用不超过256KB的 PNG 图片')
    width,height=int.from_bytes(data[16:20],'big'),int.from_bytes(data[20:24],'big')
    if not 0<width<=10000 or not 0<height<=10000:
        raise ValueError('图片尺寸无效或过大')
    return data,width,height


class Content(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = ET.Element('content')
        self.stack = [self.root]
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in {'script', 'style', 'iframe', 'object', 'svg', 'math', 'template'}:
            self.skip += 1
        if self.skip or tag not in TAGS:
            return
        if len(self.stack) > 64:
            raise ValueError('内容嵌套过深，请先清除格式')
        if tag=='img':
            values=dict(attrs);src=values.get('src','')
            if not src.startswith('data:'):
                return
            png_data(src)
            ET.SubElement(self.stack[-1],tag,{'src':src,'alt':values.get('alt','标准插图')[:200]})
            return
        node = ET.SubElement(self.stack[-1], tag)
        if tag != 'br':
            self.stack.append(node)

    def handle_endtag(self, tag):
        if self.skip:
            if tag in {'script', 'style', 'iframe', 'object', 'svg', 'math', 'template'}:
                self.skip -= 1
            return
        for i in range(len(self.stack)-1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                break

    def handle_data(self, text):
        if self.skip:
            return
        text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', text)
        parent = self.stack[-1]
        if len(parent):
            parent[-1].tail = (parent[-1].tail or '') + text
        else:
            parent.text = (parent.text or '') + text


def plain(node):
    text = node.text or ''
    if node.tag=='img':
        return '[图：'+node.get('alt','标准插图')+']'
    for child in node:
        if child.tag in BLOCKS and text and not text.endswith('\n'):
            text += '\n'
        text += plain(child) + (child.tail or '')
    if node.tag in BLOCKS or node.tag == 'br':
        text += '\n'
    if node.tag in {'td', 'th'}:
        text += '\t'
    return text


def clean(html):
    parser = Content()
    parser.feed(html)
    parser.close()
    root = parser.root
    safe = escape(root.text or '') + ''.join(ET.tostring(c, encoding='unicode', method='html') for c in root)
    return safe, re.sub(r'\n{3,}', '\n\n', plain(root)).strip()


def docx(doc, clauses):
    ns = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
    ET.register_namespace('w', ns)
    def node(parent, name, **attrs):
        return ET.SubElement(parent, '{'+ns+'}'+name, {'{'+ns+'}'+k: str(v) for k, v in attrs.items()})
    root = ET.Element('{'+ns+'}document'); body = node(root, 'body')
    images=[]
    def paragraph(parent, text='', heading=False):
        p = node(parent, 'p'); props = node(p, 'pPr')
        node(props, 'spacing', after=160, line=360, lineRule='auto')
        if heading:
            node(props, 'keepNext'); node(props, 'outlineLvl', val=0)
        run(p, text, ('b',) if heading else ())
        return p
    def run(p, text, marks=()):
        if not text:
            return
        r = node(p, 'r'); rp = node(r, 'rPr')
        node(rp, 'rFonts', ascii='Times New Roman', eastAsia='宋体')
        node(rp, 'sz', val=24)
        for m in set(marks):
            if m in {'b', 'i', 'strike'}:
                node(rp, m)
            elif m == 'u':
                node(rp, 'u', val='single')
            elif m in {'sup', 'sub'}:
                node(rp, 'vertAlign', val='superscript' if m=='sup' else 'subscript')
        t = node(r, 't'); t.set('{http://www.w3.org/XML/1998/namespace}space', 'preserve'); t.text = text
    def render(element, parent, p=None, marks=()):
        aliases = {'strong':'b', 'em':'i', 's':'strike'}
        mark = aliases.get(element.tag, element.tag)
        if mark in {'b', 'i', 'u', 'strike', 'sup', 'sub'}:
            marks = marks + (mark,)
        if element.tag=='img':
            data,width,height=png_data(element.get('src',''))
            images.append(data);index=len(images)
            scale=min(1,5500000/(width*9525),8000000/(height*9525));cx=int(width*9525*scale);cy=int(height*9525*scale)
            if p is None:
                p=paragraph(parent)
            drawing=node(node(p,'r'),'drawing')
            drawing.append(ET.fromstring(f'''<wp:inline xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><wp:extent cx="{cx}" cy="{cy}"/><wp:docPr id="{index}" name="Figure {index}"/><a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:pic><pic:nvPicPr><pic:cNvPr id="{index}" name="Figure {index}"/><pic:cNvPicPr/></pic:nvPicPr><pic:blipFill><a:blip r:embed="image{index}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill><pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData></a:graphic></wp:inline>'''))
            return p
        if element.tag == 'table':
            table = node(parent, 'tbl'); props = node(table, 'tblPr')
            node(props, 'tblW', w=0, type='auto')
            borders = node(props, 'tblBorders')
            for side in ('top','left','bottom','right','insideH','insideV'):
                node(borders, side, val='single', sz=4, color='444444')
            for row in element.iter('tr'):
                tr = node(table, 'tr')
                for cell in row:
                    if cell.tag in {'td', 'th'}:
                        tc = node(tr, 'tc')
                        render(cell, tc, marks=('b',) if cell.tag=='th' else ())
                        if not len(tc) or tc[-1].tag != '{'+ns+'}p':
                            paragraph(tc)
            return None
        if element.tag in {'ul', 'ol'}:
            for index, item in enumerate(element):
                lp = paragraph(parent, str(index+1)+'. ' if element.tag=='ol' else '• ')
                render(item, parent, lp, marks)
            return None
        if p is None or element.tag in {'p', 'div', 'blockquote'}:
            p = paragraph(parent)
        if element.tag == 'br':
            node(node(p, 'r'), 'br')
        run(p, element.text, marks)
        for child in element:
            p = render(child, parent, p, marks)
            if child.tail:
                if p is None:
                    p = paragraph(parent)
                run(p, child.tail, marks)
        return p
    paragraph(body, doc['number'], True)
    paragraph(body, doc['title'], True)
    for c in clauses:
        paragraph(body, (c['number']+' '+c['title']).strip(), True)
        parser = Content(); parser.feed(c.get('html') or from_text(c['body'])); parser.close()
        render(parser.root, body)
    section = node(body, 'sectPr')
    node(section, 'pgSz', w=11906, h=16838)
    node(section, 'pgMar', top=1440, right=1440, bottom=1440, left=1440)
    output = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(onlyoffice.make_docx(''))) as template, zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as package:
        for name in template.namelist():
            content=ET.tostring(root, encoding='utf-8', xml_declaration=True) if name=='word/document.xml' else template.read(name)
            if name=='[Content_Types].xml' and images:
                content=content.replace(b'</Types>',b'<Default Extension="png" ContentType="image/png"/></Types>')
            package.writestr(name,content)
        if images:
            rels=ET.Element('Relationships',{'xmlns':'http://schemas.openxmlformats.org/package/2006/relationships'})
            for index,data in enumerate(images,1):
                name=f'media/image{index}.png'
                ET.SubElement(rels,'Relationship',{'Id':f'image{index}','Type':'http://schemas.openxmlformats.org/officeDocument/2006/relationships/image','Target':name})
                package.writestr('word/'+name,data)
            package.writestr('word/_rels/document.xml.rels',ET.tostring(rels,encoding='utf-8',xml_declaration=True))
    return output.getvalue()
