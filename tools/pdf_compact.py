def article_blocks(blocks, post):
    from export_pdf import latex_url

    def compact(node):
        if isinstance(node, list):
            return [compact(item) for item in node]
        if isinstance(node, dict):
            if node.get('t') == 'Header':
                return {'t': 'Para', 'c': [{'t': 'Strong', 'c': compact(node['c'][2])}]}
            return {key: compact(value) for key, value in node.items()}
        return node

    qr = (
        f'\\ArchiveArticle{{{post["id"]}}}\n'
        '\\begin{wrapfigure}[7]{r}{15mm}\n'
        '\\resizebox{15mm}{!}{\\qrcode[height=15mm,padding,level=M,nolink]{'
        + latex_url(post['canonical']) + '}}\n\\end{wrapfigure}'
    )
    content = compact(blocks)
    content.insert(0, {'t': 'RawBlock', 'c': ['latex', qr]})
    content.insert(2, {'t': 'RawBlock', 'c': ['latex', r'\vspace{0.8bp}']})
    content.append({'t': 'RawBlock', 'c': ['latex', f'\\ArchiveEnd{{{post["id"]}}}']})
    return content
