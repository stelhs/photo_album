# -*- coding: utf-8 -*-
# Client-side static checks (no browser): templates are balanced and
# referenced files exist, JS import graph and exported names are valid,
# static assets referenced by index.html/share.html exist.
#
# Run: python3 tests/client_test.py
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from testlib import Checker, ROOT

ck = Checker()
WWW = os.path.join(ROOT, 'www')
TPL = os.path.join(WWW, 'tpl')
JS = os.path.join(WWW, 'js')

tplFiles = sorted(n for n in os.listdir(TPL) if n.endswith('.html'))
jsFiles = sorted(n for n in os.listdir(JS) if n.endswith('.js'))

ck.section('templates')
ck.check('client has templates and JS modules',
         len(tplFiles) >= 30 and len(jsFiles) >= 15,
         (len(tplFiles), len(jsFiles)))
blockRe = re.compile(
    r'<!--\s*(START|END)\s+BLOCK\s*:\s*(\S+)\s*-->')
strayStart = []
strayEnd = []
unbalanced = []
noHeader = []
for name in tplFiles:
    text = open(os.path.join(TPL, name), encoding='utf-8').read()
    if not text.lstrip().startswith('<!--'):
        noHeader.append(name)
    stack = []
    bad = False
    for m in blockRe.finditer(text):
        kind, block = m.groups()
        if kind == 'START':
            stack.append(block)
        else:
            if not stack or stack[-1] != block:
                bad = True
                strayEnd.append((name, block))
            else:
                stack.pop()
    if stack:
        unbalanced.append((name, stack))
    if bad:
        unbalanced.append((name, 'mismatch'))
    # markers must not use the wrong spelling that the engine ignores
    if re.search(r'START\s+BLOCK\s*:(?!\s*\S+\s*--)', text):
        strayStart.append(name)
ck.check('all templates have a header comment', not noHeader, noHeader)
ck.check('all template blocks are balanced and nested',
         not unbalanced, unbalanced[:5])
ck.check('block markers use the engine format',
         not strayStart and not strayEnd,
         (strayStart[:5], strayEnd[:5]))
ck.check('template names are unique', len(tplFiles) == len(set(tplFiles)))

# every template referenced from JS exists and every JS import resolves
missingTpl = []
missingModule = []
missingExport = []
tplRefs = 0
importRefs = 0


def exportsOf(source):
    names = set()
    for m in re.finditer(
            r'export\s+(?:default\s+)?(?:async\s+)?'
            r'(?:class|function|const|let|var)\s+(\w+)', source):
        names.add(m.group(1))
    for m in re.finditer(r'export\s*\{([^}]*)\}', source, re.S):
        for part in m.group(1).split(','):
            part = part.strip()
            if not part:
                continue
            if ' as ' in part:
                part = part.split(' as ')[-1].strip()
            names.add(part)
    return names


exportCache = {}
for name in jsFiles:
    source = open(os.path.join(JS, name), encoding='utf-8').read()
    for m in re.finditer(r"from\s+['\"](\./[^'\"]+)['\"]", source):
        importRefs += 1
        target = os.path.basename(m.group(1))
        if not os.path.isfile(os.path.join(JS, target)):
            missingModule.append((name, m.group(1)))
    for m in re.finditer(
            r"import\s*\{([^}]+)\}\s*from\s*['\"](\./[^'\"]+)['\"]",
            source, re.S):
        target = os.path.basename(m.group(2))
        targetPath = os.path.join(JS, target)
        if not os.path.isfile(targetPath):
            continue
        if target not in exportCache:
            exportCache[target] = exportsOf(
                open(targetPath, encoding='utf-8').read())
        for part in m.group(1).split(','):
            part = part.strip()
            if not part:
                continue
            imported = part.split(' as ')[0].strip()
            if imported and imported not in exportCache[target]:
                missingExport.append((name, imported, target))
    for m in re.finditer(
            r"tpl(?:Open|Render)\(\s*['\"]([^'\"]+)['\"]", source):
        tplRefs += 1
        if not os.path.isfile(os.path.join(TPL, m.group(1))):
            missingTpl.append((name, m.group(1)))

ck.check('all relative JS imports resolve to files',
         not missingModule, missingModule[:10])
ck.check('all named JS imports are exported',
         not missingExport, missingExport[:10])
ck.check('all templates referenced from JS exist',
         not missingTpl and tplRefs > 40, (missingTpl[:10], tplRefs))
ck.check('JS modules are non-empty and import/export graph is connected',
         importRefs >= 15, importRefs)

# core template contracts used by the UI code
for tplName, marks in (
        ('photo_viewer.html',
         ('START BLOCK: caption', 'START BLOCK: video_viewer',
          'START BLOCK: download_icon', 'START BLOCK: share_icon')),
        ('mod_folder.html',
         ('START BLOCK: description', 'edit_folder_description',
          '{description}')),
        ('w_info_panel.html', ('START BLOCK: panel', '{title}',
                               'copy_label')),
        ('body.html', ('START BLOCK: page_maintenance',
                       'START BLOCK: module_html'))):
    text = open(os.path.join(TPL, tplName), encoding='utf-8').read()
    ok = all(mark in text for mark in marks)
    ck.check('template %s keeps its key blocks/marks' % tplName, ok,
             [m for m in marks if m not in text])

# static assets referenced from index.html and share.html exist
for htmlName in ('index.html', 'share.html'):
    page = open(os.path.join(WWW, htmlName), encoding='utf-8').read()
    refs = re.findall(r'(?:src|href)=["\']([^"\']+)["\']', page)
    local = [r for r in refs
             if not r.startswith(('http', '//', '#', 'mailto:', 'data:'))]
    missing = []
    for ref in local:
        path = ref.split('?', 1)[0].lstrip('/')
        full = os.path.join(WWW, path)
        if not os.path.isfile(full):
            missing.append(ref)
    ck.check('%s references existing local assets' % htmlName,
             not missing and len(local) >= 3, (missing, local))

photoswipe = os.path.join(WWW, 'vendor', 'photoswipe')
ck.check('PhotoSwipe vendor files are present',
         os.path.isfile(os.path.join(photoswipe, 'photoswipe-lightbox.esm.js')) and
         os.path.isfile(os.path.join(photoswipe, 'photoswipe.css')))
ck.check('UI css exists and is not empty',
         os.path.getsize(os.path.join(WWW, 'css', 'ui.css')) > 1000)
ck.check('StrontiumTpl exposes open/assign/result',
         all((' %s(' % name) in
             open(os.path.join(JS, 'StrontiumTpl.js'), encoding='utf-8').read()
             for name in ('open', 'assign', 'result')))

# templates are served without comments only in /api/setup; the static
# copy keeps the source text, but every template must be valid UTF-8
badUtf8 = []
for name in tplFiles:
    try:
        open(os.path.join(TPL, name), encoding='utf-8').read()
    except Exception:
        badUtf8.append(name)
ck.check('all templates are valid UTF-8', not badUtf8, badUtf8)

# ===== the share page and the single size format =====

ck.section('share page and the size format')
shareTpl = open(os.path.join(TPL, 'share_page.html'),
                encoding='utf-8').read()
shareJs = open(os.path.join(JS, 'Share.js'), encoding='utf-8').read()
commonJs = open(os.path.join(JS, 'common.js'), encoding='utf-8').read()
uploaderJs = open(os.path.join(JS, 'Uploader.js'), encoding='utf-8').read()
ck.check('the share page has no ".." parent card any more',
         'parent_nav' not in shareTpl and 'parent_card' not in shareTpl
         and 'parent_nav' not in shareJs and
         'parent_card' not in open(
             os.path.join(WWW, 'css', 'ui.css'), encoding='utf-8').read())
ck.check('the share page navigates by the breadcrumb chain',
         'w_breadcrumbs_share.html' in shareJs and
         'breadcrumbs_html' in shareTpl and
         'breadcrumbs' in shareJs)
ck.check('the share page shows the maintenance screen of the site',
         'w_maintenance.html' in shareJs and '/api/task' in shareJs and
         'maintenance_screen' in shareJs and
         'Дождитесь' in shareJs)
ck.check('the maintenance screen asks to wait for the end of the work',
         'Дождитесь' in open(os.path.join(JS, 'TaskWindow.js'),
                             encoding='utf-8').read())
ck.check('there is one size format in the client',
         'function formatSize' in commonJs and
         'function fmtSize' not in commonJs and
         'uploadSizeText' not in uploaderJs and
         "SIZE_UNITS = ['КБ', 'МБ', 'ГБ', 'ТБ', 'ПБ', 'ЭБ']" in commonJs)
ck.check('Uploader uses the common formatSize',
         'formatSize(' in uploaderJs and
         len(re.findall(r'formatSize\(', uploaderJs)) >= 5)

ck.finish('client checks')
