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
# 11.9: the modal card of one photo (PhotoCard.js + w_photo_card.html)
cardJs = open(os.path.join(JS, 'PhotoCard.js'), encoding='utf-8').read()
cardTpl = open(os.path.join(TPL, 'w_photo_card.html'),
               encoding='utf-8').read()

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
taskJs0 = open(os.path.join(JS, 'TaskWindow.js'), encoding='utf-8').read()
uiJs0 = open(os.path.join(JS, 'Ui.js'), encoding='utf-8').read()
handlersPy0 = open(os.path.join(ROOT, 'src', 'Ui_HttpHandlers.py'),
                  encoding='utf-8').read()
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
ck.check('the share page does not wait out the maintenance screen '
         '(17.21)',
         'w_maintenance.html' not in shareJs and
         '/api/task' not in shareJs and
         'maintenance_screen' not in shareJs and
         'startMaintenanceWatch' not in shareJs and
         "url.startswith('/s/')" in handlersPy0 and
         "url.startswith('/api/share/')" in handlersPy0 and
         # the SPA does not boot on the share page: Ui.js is in its
         # import graph, but the page has no #mainContent
         "if ($$('mainContent')) {" in uiJs0 and
         "new Ui()" in uiJs0)
ck.check('the maintenance screen only says that the site is unavailable '
         '(17.21)',
         'Сайт временно недоступен' in taskJs0 and
         'Подождите, пожалуйста, сайт будет доступен ' in taskJs0 and
         'Дождитесь' not in taskJs0 and
         # the non-administrator never sees the name of the task
         "'title': 'Сайт временно недоступен'" in taskJs0 and
         "task['title']" not in taskJs0.split('function showMaintenance')[1]\
             .split('function ')[0] and
         'не позднее чем через' not in
         taskJs0.split('function showMaintenance')[1].split('function ')[0]
         and
         'Сайт временно недоступен' in uiJs0 and
         'будет доступен чуть позже' in uiJs0 and
         'Дождитесь' not in uiJs0)
ck.check('there is one size format in the client',
         'function formatSize' in commonJs and
         'function fmtSize' not in commonJs and
         'uploadSizeText' not in uploaderJs and
         "SIZE_UNITS = ['КБ', 'МБ', 'ГБ', 'ТБ', 'ПБ', 'ЭБ']" in commonJs)
ck.check('Uploader uses the common formatSize',
         'formatSize(' in uploaderJs and
         len(re.findall(r'formatSize\(', uploaderJs)) >= 5)

# ===== 21: the speed of the phone page (todo5) =====

ck.section('speed of the phone page (21)')
taskJs = open(os.path.join(JS, 'TaskWindow.js'), encoding='utf-8').read()
statusJs = open(os.path.join(JS, 'ModStatus.js'), encoding='utf-8').read()
folderJs = open(os.path.join(JS, 'ModFolder.js'), encoding='utf-8').read()
treeJs = open(os.path.join(JS, 'ModAlbumTree.js'), encoding='utf-8').read()
viewerJs = open(os.path.join(JS, 'PhotoViewer.js'), encoding='utf-8').read()
tplJs = open(os.path.join(JS, 'StrontiumTpl.js'), encoding='utf-8').read()
uiJs = open(os.path.join(JS, 'Ui.js'), encoding='utf-8').read()
tileTpl = open(os.path.join(TPL, 'w_photo_tile.html'),
               encoding='utf-8').read()
viewerTpl = open(os.path.join(TPL, 'photo_viewer.html'),
                 encoding='utf-8').read()
ck.check('the task state is a long-poll with a hidden-tab pause (21.4)',
         "'wait': WAIT_SECONDS" in taskJs and
         'document.hidden' in taskJs and
         'visibilitychange' in taskJs and
         'RETRY_MS' in taskJs and
         'setInterval(poll' not in taskJs)
ck.check('the share page keeps no task poll at all (21.4)',
         '/api/task' not in shareJs and
         'document.hidden' not in shareJs and
         'setInterval' not in shareJs)
ck.check('the status page polls 3 s in quiet times and 1 s while busy',
         'static POLL_MS = 3000' in statusJs and
         'static POLL_BUSY_MS = 1000' in statusJs and
         'document.hidden' in statusJs)
# 21.3: the thumbnail goes into the queue (data-thumb); the link of the
# tile still opens the 1280 px preview in the viewer
ck.check('a tile shows the thumbnail and the viewer the preview (21.2)',
         'data-thumb="{thumb}"' in tileTpl and
         'href="{preview}"' in tileTpl and
         'data-photo-original="{original}"' in tileTpl)
ck.check('the viewer loads the original only on demand (21.2)',
         'showOriginal' in viewerJs and 'ORIGINAL_ZOOM' in viewerJs and
         'original_icon' in viewerJs and
         'viewer_hd' in viewerTpl and
         'photoOriginal' in viewerJs)
ck.check('PhotoSwipe is loaded on demand, not imported statically (21.5)',
         "import('../vendor/photoswipe/" in viewerJs and
         "from '../vendor/photoswipe" not in viewerJs and
         'export async function lightboxOpen' in viewerJs)
ck.check('a long folder comes in portions of 100 rows (21.3)',
         'static PAGE = 100' in folderJs and
         'loadMore()' in folderJs and
         'IntersectionObserver' in folderJs and
         "'limit': wantEdit ? 0 : ModFolder.PAGE" in folderJs and
         'loadMore()' in treeJs and 'static PAGE = 100' in treeJs)
ck.check('the folder page makes no second request for archives (21.3)',
         "/api/archives" not in folderJs and
         "/api/archives" not in treeJs and
         "folder['archives']" in folderJs and
         "folder['archives']" in treeJs)
ck.check('the templates carry the "show more" button (21.3)',
         all('START BLOCK: more_btn' in
             open(os.path.join(TPL, name), encoding='utf-8').read()
             for name in ('mod_folder.html', 'mod_album_tree.html',
                          'share_page.html')) and
         'photos_more' in folderJs and 'loadMore()' in shareJs)
ck.check('the template engine caches its block patterns (21.3)',
         'blockPairCache' in tplJs and 'skeletonCache' in tplJs and
         'new RegExp' in tplJs and
         tplJs.count('new RegExp') <= 3)
ck.check('the client keeps the templates by version (21.5)',
         'pa_templates' in uiJs and 'templateStoreLoad' in uiJs and
         "params['v'] = stored['version']" in uiJs)
ck.check('the share page portions its public rows too (21.3)',
         'loadMore' in shareJs and 'photosTotal' in shareJs and
         "params.set('limit', PAGE)" in shareJs.replace("'limit': PAGE", "x")
         or "'limit': PAGE" in shareJs)

# ===== 21.2/15.5/13.10: the HD button, the tags and the sync servers =====

ck.section('the HD button, the tags and the sync servers')
tagsJs = open(os.path.join(JS, 'Tags.js'), encoding='utf-8').read()
cssJs = open(os.path.join(WWW, 'css', 'ui.css'),
             encoding='utf-8').read()
statusTpl = open(os.path.join(TPL, 'mod_status.html'),
                 encoding='utf-8').read()
folderTpl = open(os.path.join(TPL, 'mod_folder.html'),
                 encoding='utf-8').read()
cardsTpl = open(os.path.join(TPL, 'w_folder_card.html'),
                encoding='utf-8').read()
searchJs = open(os.path.join(JS, 'ModSearch.js'), encoding='utf-8').read()
ck.check('the HD button has three states: grey, blue, green (21.2)',
         'viewer_hd_loading' in viewerJs and
         'viewer_hd_on' in viewerJs and
         'syncOriginalButton' in viewerJs and
         '.viewer_hd_loading .viewer_hd {' in cssJs and
         '.viewer_hd_on .viewer_hd {' in cssJs and
         "classList.toggle('viewer_hd_loading', loading)" in viewerJs and
         "classList.toggle('viewer_hd_on', shown)" in viewerJs and
         'background-color: #2f7fd1' in cssJs and
         'background-color: #35b46c' in cssJs and
         'border-radius: 50%' in cssJs)
showOrig = viewerJs[viewerJs.index('export function showOriginal'):
                    viewerJs.index('export function showPreview')]
shownAt = showOrig.index('slide.pswpOriginalShown = true')
ck.check('the HD button turns blue at the click and green when loaded',
         showOrig.index('syncOriginalButton(pswp, slide)') <
         showOrig.index('img.src = url') and
         showOrig.index('img.addEventListener(') >
         showOrig.index("slide.pswpOriginalLoading = true") and
         'notify(' in showOrig and
         'syncOriginalButton(pswp, pswp.currSlide)' in
         showOrig[showOrig.index('error: () => {'):],
         showOrig[:200])
ck.check('the tags are links to the search by a tag (15.5)',
         'export function tagLink' in tagsJs and
         'export function tagsHtml' in tagsJs and
         "mklink('search', {'tag'" in tagsJs and
         '<a class="tag" href="{link}">{title}</a>' in cardsTpl and
         '<a class="tag" href="{link}">{title}</a>' in folderTpl and
         'tags_html' in tileTpl and
         'tags_html' in viewerTpl and
         'tagsHtml(' in folderJs and 'tagsHtml(' in treeJs and
         'tagsHtml(' in searchJs and 'tagsHtml(' in viewerJs)
ck.check('the viewer caption closes and opens the search by a tag (15.5)',
         'slideTags' in viewerJs and
         "e.target.closest('a.tag')" in viewerJs and
         'pswp.close()' in viewerJs and
         "window.location.hash = href" in viewerJs)
ck.check('the tag field offers the existing tags (15.5)',
         'export class TagsSuggest' in tagsJs and
         "/api/tags" in tagsJs and
         'new TagsSuggest(this.ui, \'edit_folder_tags\'' in folderJs and
         "new TagsSuggest(this.ui, 'photo_card_tags'" in cardJs and
         'id="edit_folder_tags_hint"' in folderTpl and
         'id="photo_card_tags_hint"' in cardTpl and
         '.tags_hint' in cssJs)
ck.check('the search page understands a tag search (15.5)',
         "args['tag']" in searchJs and
         "params['tag'] = tag" in searchJs and
         'async search(query, tag=' in searchJs)
ck.check('the status page offers the list of the sync servers (13.10)',
         'id="status_sync_server"' in statusTpl and
         'syncServers' in statusJs and
         'fillSyncServers' in statusJs and
         "'server': server" in statusJs and
         '.sync_box' in cssJs)

# ===== 21.2/21.3/11.7/13.4: the resolution line, the thumbnail queue,
# the big photo of the edit mode and the clickable share path =====

ck.section('resolution line, thumbnail queue, edit photo, share path')
thumbJs = open(os.path.join(JS, 'ThumbQueue.js'), encoding='utf-8').read()
shareJs = open(os.path.join(JS, 'Share.js'), encoding='utf-8').read()
uiJs2 = open(os.path.join(JS, 'Ui.js'), encoding='utf-8').read()
editTpl = open(os.path.join(TPL, 'w_photo_edit_tile.html'),
               encoding='utf-8').read()
viewerTpl2 = open(os.path.join(TPL, 'photo_viewer.html'),
                  encoding='utf-8').read()
editViewerTpl = open(os.path.join(TPL, 'w_edit_viewer.html'),
                     encoding='utf-8').read()
shareRowTpl = open(os.path.join(TPL, 'w_status_share_row.html'),
                   encoding='utf-8').read()
ck.check('the viewer caption shows the loaded and the loading size (21.2)',
         'caption_resolution' in viewerTpl2 and
         '{resolution}' in viewerTpl2 and
         'export function resolutionText' in viewerJs and
         'export function previewSizeText' in viewerJs and
         'показано' in viewerJs and 'загружается' in viewerJs and
         "tpl.assign('caption_resolution'" in viewerJs and
         'pswp__resolution' in cssJs and
         "root.addEventListener('load', onLoad, true)" in viewerJs and
         'pswp.captionUpdate = update' in viewerJs and
         "'previewSize': confInt(s.conf.photoalbum, 'previewSize'," in
         open(os.path.join(ROOT, 'src', 'Ui_HttpHandlers.py'),
              encoding='utf-8').read())
ck.check('the viewer caption has no folder counters line (11.8)',
         'caption_folder' not in viewerTpl2 and
         'galleryCountersText' not in viewerJs and
         'grid.dataset.photosTotal' not in folderJs and
         'grid.dataset.photosTotal' not in treeJs and
         'grid.dataset.childCount' not in shareJs)
ck.check('thumbnails are loaded by the queue, not all at once (21.3)',
         'export class ThumbQueue' in thumbJs and
         'static LIMIT = 2' in thumbJs and
         'IntersectionObserver' in thumbJs and
         "img[data-thumb]" in thumbJs and
         'static cancel()' in thumbJs and
         'ThumbQueue.cancel()' in uiJs2 and
         'ThumbQueue.attach(this.divMainContent)' in uiJs2 and
         'ThumbQueue.attach(photoGrid)' in folderJs and
         'ThumbQueue.attach(photoGrid)' in treeJs and
         'ThumbQueue.attach(photoGrid)' in shareJs and
         'ThumbQueue.attach(this.div)' in shareJs and
         'data-thumb=' in tileTpl and
         'src="{thumb}"' not in tileTpl and
         'loading="lazy"' not in tileTpl and
         'data-thumb=' in editTpl and
         'data-thumb="{cover}"' in cardsTpl)
ck.check('a click on a photo tile in edit mode opens the big photo (11.7)',
         'photoView' in editTpl and
         'data-preview=' in editTpl and
         'data-original=' in editTpl and
         "ui.pushUiEvent('photoSelect', this.dataset)" in editTpl and
         'START BLOCK: edit_viewer' in editViewerTpl and
         'editViewerSelect' in editViewerTpl and
         'editViewerEdit' in editViewerTpl and
         'editViewerDelete' in editViewerTpl and
         'editViewerOriginal' in editViewerTpl and
         'openEditViewer' in folderJs and
         'closeEditViewer' in folderJs and
         'onEditViewerSelect' in folderJs and
         'onEditViewerEdit' in folderJs and
         'onEditViewerDelete' in folderJs and
         "case 'photoView':" in folderJs and
         '.edit_viewer {' in cssJs and
         '.edit_viewer_img {' in cssJs)
treeTpl = open(os.path.join(TPL, 'mod_album_tree.html'),
               encoding='utf-8').read()
ck.check('the album tree page shows the counters of the opened folder '
         '(10.4.1)',
         'START BLOCK: folder_header' in treeTpl and
         '<div class="folder_meta">{meta}</div>' in treeTpl and
         "tpl.assign('folder_header'" in treeJs and
         "this.folderMeta(folder)" in treeJs and
         "'meta': escapeHtml(this.folderMeta(folder))" in treeJs and
         'if (this.path) {' in treeJs)
uploadJs = open(os.path.join(JS, 'Uploader.js'),
                encoding='utf-8').read()
ck.check('the page and the server agree on the date album flag (7.4)',
         "data['dateTitle'] = true" in uploadJs and
         "createDateFolder=1" not in uploadJs and
         "args.get('createDateAlbum'," in handlersPy0 and
         'createDateFolder' in handlersPy0)
ck.check('the shared folders path is clickable breadcrumbs (13.4)',
         'breadcrumbs_html' in shareRowTpl and
         'path_text' not in shareRowTpl and
         'sharePathHtml' in statusJs and
         "tplRender('w_breadcrumbs.html', 'crumb_link'" in statusJs and
         "'breadcrumbs': folder.breadcrumbs()" in
         open(os.path.join(ROOT, 'src', 'Albums.py'),
              encoding='utf-8').read())

# ===== 13.4.1/21.2: the upload queue with the play circle and the
# resolution line of the viewer =====

ck.section('upload queue: retry, cancel, resume; resolution line')
uiJs3 = open(os.path.join(JS, 'Ui.js'), encoding='utf-8').read()
uploadRowTpl = open(os.path.join(TPL, 'w_upload_row.html'),
                    encoding='utf-8').read()
ck.check('a cancelled or a failed upload offer a green play circle '
         '(13.4.1)',
         'resumeFile(' in uploadJs and
         'upload_row_play' in uploadJs and
         'rowActionKind' in uploadJs and
         '&#9654;</a>' in uploadJs and
         '&#10005;</a>' in uploadJs and
         'onclick="ui.uploader.resumeFile(' in uploadJs and
         '{action}' in uploadRowTpl and
         'upload_row_action' in uploadRowTpl and
         '.upload_row_play {' in cssJs and
         'background-color: #35b46c' in cssJs and
         'border-radius: 50%' in cssJs)
ck.check('the row button is not rebuilt while the file is uploading '
         '(13.4.1)',
         'row.actionKind != kind' in uploadJs and
         'row.actionKind = this.rowActionKind(row)' in uploadJs and
         'this.rowActionHtml(row, index)' in uploadJs)
ck.check('a file lost by a broken connection is sent again (13.4.1)',
         'static TRIES = 5' in uploadJs and
         'static RETRY_DELAY = 2000' in uploadJs and
         'Uploader.sleep(Uploader.RETRY_DELAY' in uploadJs and
         'isNetworkError' in uploadJs and
         "code == 'network'" in uploadJs and
         'async runQueue()' in uploadJs and
         'this.pending.push(index)' in uploadJs and
         "'network')" in uiJs3 and
         'static STALL_MS = 45000' in uiJs3 and
         'stallTimer' in uiJs3 and
         'xhr.upload.onloadstart' in uiJs3 and
         'xhr.upload.onload = () => clearStall()' in uiJs3)
ck.check('the resolution line reads the photo, not its placeholder '
         '(21.2)',
         "classList.contains('pswp__img--placeholder')" in viewerJs and
         'slide.content' in viewerJs and
         'img.complete && img.naturalWidth' in viewerJs and
         'slide.pswpShownSize' in viewerJs and
         'slide.pswpShownKind' in viewerJs and
         'loadingKind != shownKind' in viewerJs and
         'slide.imageUpdate = update' not in viewerJs and
         'pswp.captionUpdate = update' in viewerJs)

# ===== 21.7: the priority of the photo on the screen =====

ck.section('21.7: the photo on the screen goes first')
loadsJs = open(os.path.join(JS, 'ViewerLoads.js'), encoding='utf-8').read()
thumbJs2 = open(os.path.join(JS, 'ThumbQueue.js'),
                encoding='utf-8').read()
folderJs2 = open(os.path.join(JS, 'ModFolder.js'), encoding='utf-8').read()
ck.check('the viewer loads the neighbours by itself, one at a time (21.7)',
         'export class ViewerLoads' in loadsJs and
         "pswp.on('lazyLoad', (e) => e.preventDefault())" in loadsJs and
         "pswp.on('contentLoadImage', (e) => this.onLoadImage(e))" in
         loadsJs and
         'e.preventDefault()' in loadsJs and
         'preload: [0, 0]' in viewerJs and
         'new ViewerLoads(pswp)' in viewerJs and
         'pswp.loads.init()' in viewerJs and
         'startBackground(' in loadsJs and
         'startSlide(' in loadsJs and
         'startRest()' in loadsJs and
         'currBusy()' in loadsJs)
ck.check('the original (HD) stops every other picture of the viewer '
         '(21.7)',
         'originalStarted()' in loadsJs and 'originalFinished()' in loadsJs and
         'pswp.loads.originalStarted()' in viewerJs and
         'pswp.loads.originalFinished()' in viewerJs and
         'cancelBackground()' in loadsJs and
         "element.removeAttribute('src')" in loadsJs and
         'pswp.loads.originalStarted()' in
         viewerJs[viewerJs.index('export function showOriginal'):
                  viewerJs.index('export function showPreview')])
ck.check('the viewer marks its requests with priority (21.7)',
         'export function priorityUrl(url)' in viewerJs and
         "'priority=1'" in viewerJs and
         'itemData.src = priorityUrl(itemData.src)' in viewerJs and
         "priorityUrl(data['preview'])" in folderJs2 and
         "args.get('priority')" in
         open(os.path.join(ROOT, 'src', 'Ui_HttpHandlers.py'),
              encoding='utf-8').read() and
         'priority=False' in
         open(os.path.join(ROOT, 'src', 'Albums_Blobs.py'),
              encoding='utf-8').read())
ck.check('the tiles behind the viewer wait for it and go on after it '
         '(21.7)',
         'static paused = false' in thumbJs2 and
         'static pause()' in thumbJs2 and
         'static resume()' in thumbJs2 and
         'static idle()' in thumbJs2 and
         'static onIdle(cb)' in thumbJs2 and
         'ThumbQueue.onIdle(() => this.schedule())' in loadsJs and
         'ThumbQueue.pause()' in loadsJs and
         'ThumbQueue.idle()' in loadsJs and
         'ThumbQueue.resume()' in loadsJs and
         'ThumbQueue.pause()' in viewerJs and
         'ThumbQueue.resume()' in viewerJs and
         'ThumbQueue.pause()' in folderJs2 and
         'ThumbQueue.resume()' in folderJs2 and
         '!ThumbQueue.paused' in thumbJs2 and
         'if (ThumbQueue.paused)' in thumbJs2)
ck.check('the viewer order is: the photo, the next, the previous, the '
         'tiles, the rest (21.7)',
         loadsJs.index('startSlide(this.pswp.currIndex + 1)') <
         loadsJs.index('startSlide(this.pswp.currIndex - 1)') and
         loadsJs.index('startSlide(this.pswp.currIndex - 1)') <
         loadsJs.index('ThumbQueue.idle()') and
         loadsJs.index('ThumbQueue.idle()') <
         loadsJs.index('this.startRest()') and
         'nextRestIndex()' in loadsJs and
         'restLoaded' in loadsJs and
         'loadSlideByIndex(index)' in loadsJs)
ck.check('the background images ask for a low priority (21.7)',
         "img.fetchPriority = 'low'" in thumbJs2 and
         "element.fetchPriority = 'high'" in loadsJs and
         "img.fetchPriority = 'high'" in viewerJs and
         "content.element.fetchPriority = 'high'" in loadsJs)

# ===== 11.8/11.9/11.3.2/17.10.1: the folder edit without crosses, the
# modal photo card, the pencil and the bin of the viewer, the warning
# file delete =====

ck.section('11.8/11.9/11.3.2: the edit mode, the photo card, the viewer')
editTileTpl = open(os.path.join(TPL, 'w_photo_edit_tile.html'),
                   encoding='utf-8').read()
videoEditTpl = open(os.path.join(TPL, 'w_video_edit_tile.html'),
                    encoding='utf-8').read()
folderTpl2 = open(os.path.join(TPL, 'mod_folder.html'),
                  encoding='utf-8').read()
viewerTpl3 = open(os.path.join(TPL, 'photo_viewer.html'),
                  encoding='utf-8').read()
tileTpl2 = open(os.path.join(TPL, 'w_photo_tile.html'),
                encoding='utf-8').read()
statusJs2 = open(os.path.join(JS, 'ModStatus.js'), encoding='utf-8').read()
warnTpl = open(os.path.join(TPL, 'w_status_warning_row.html'),
               encoding='utf-8').read()
treeJs2 = open(os.path.join(JS, 'ModAlbumTree.js'), encoding='utf-8').read()
baseJs = open(os.path.join(JS, 'ModuleBase.js'), encoding='utf-8').read()
handlersPy = open(os.path.join(ROOT, 'src', 'Ui_HttpHandlers.py'),
                  encoding='utf-8').read()
albumsPy = open(os.path.join(ROOT, 'src', 'Albums.py'),
                encoding='utf-8').read()
presenterPy = open(os.path.join(ROOT, 'src', 'Album_Presenter.py'),
                   encoding='utf-8').read()
ck.check('the tiles of the edit mode have no cross, the selected ones are '
         'deleted by the button (11.8)',
         'photo_del' not in editTileTpl and
         'photo_del' not in videoEditTpl and
         'photoDelete' not in editTileTpl and
         "ui.pushUiEvent('deleteSelected')" in folderTpl2 and
         'Удалить выбранные' in folderTpl2 and
         "case 'deleteSelected':" in folderJs2 and
         'onDeleteSelected()' in folderJs2 and
         "requestPost('/api/folder/photo/delete'" in folderJs2 and
         'photo_del' not in folderTpl2)
ck.check('there is no "Back" button any more (11.8)',
         'Назад' not in folderTpl2 and
         'back_link' not in folderTpl2 and
         'back_link' not in folderJs2 and
         'backLink' not in folderJs2 and
         'Назад' not in open(os.path.join(TPL, 'mod_album_tree.html'),
                             encoding='utf-8').read())
ck.check('the edit of a folder comes back to the page it was opened from '
         '(11.8)',
         "'from': 'album_tree'" in treeJs2 and
         "args['from'] == 'album_tree'" in folderJs2 and
         'cancelLink(' in folderJs2 and
         "this.cancelLink(resp['path'])" in folderJs2 and
         "this.closeEditViewer(false)" in folderJs2)
ck.check('the photo card is a modal window over the whole site (11.9)',
         'export class PhotoCard' in cardJs and
         'modal_overlay photo_card_overlay' in cardTpl and
         'photo_card_img' in cardTpl and
         'photo_card_description' in cardTpl and
         'photo_card_tags' in cardTpl and
         'photo_card_privacy' in cardTpl and
         'photo_card_folders' in cardTpl and
         'photo_card_actions' in cardTpl and
         "tplOpen('w_photo_card.html')" in cardJs and
         "requestGet(\n                '/api/media/'" in cardJs and
         "'/api/photo/update'" in cardJs and
         'this.photoCard = new PhotoCard(this)' in uiJs and
         '.photo_card {' in cssJs and
         '.photo_card_overlay {' in cssJs and
         'z-index: 100200' in cssJs and
         'photo_edit_section' not in folderTpl2 and
         'assignPhotoEdit' not in folderJs2)
ck.check('"Отмена" of the card returns to the same photo of the viewer '
         '(11.9, 11.3.2)',
         'onclick="ui.photoCard.close()">Отмена</a>' in cardTpl and
         'export function slideViewData' in viewerJs and
         "options.onEdit(slideViewData(pswp, slide))" in viewerJs and
         "applyViewerMeta(this.lightbox.pswp" in baseJs and
         'export function applyViewerMeta' in viewerJs)
ck.check('the card closes without changing the address or reloading the '
         'page (11.9)',
         'window.location.hash' not in cardJs and
         'this.close()' in cardJs and
         "uidocument" not in cardJs and
         'class="photo_card" onclick="event.stopPropagation()"' in
         cardTpl)
ck.check('the viewer has the pencil (the card) and the bin (delete) '
         'buttons (11.3.2)',
         'export function registerEditButton' in viewerJs and
         'export function registerDeleteButton' in viewerJs and
         "name: 'edit-button'" in viewerJs and
         "name: 'delete-button'" in viewerJs and
         'photo_viewer.html\', \'edit_icon\'' in viewerJs and
         'photo_viewer.html\', \'delete_icon\'' in viewerJs and
         'START BLOCK: edit_icon' in viewerTpl3 and
         'START BLOCK: delete_icon' in viewerTpl3 and
         'viewer_circle_del' in viewerTpl3 and
         '.viewer_circle {' in cssJs and
         'registerEditButton(lightbox, pswp, provider, options)' in viewerJs and
         'registerDeleteButton(lightbox, pswp, provider, options)' in viewerJs
         )
ck.check('the pencil and the bin are only for those the server allows '
         '(11.3.2)',
         "row['canDelete'] = access.canDeletePhoto(album, hash)" in
         presenterPy and
         "row['canEdit'] = access.canEditPhotoMeta(hash)" in presenterPy and
         'data-photo-can-edit="{canEdit}"' in tileTpl2 and
         'data-photo-can-delete="{canDelete}"' in tileTpl2 and
         "itemData.photoCanEdit = linkEl.dataset.photoCanEdit == '1'" in
         viewerJs and
         "itemData.photoCanDelete = linkEl.dataset.photoCanDelete == '1'" in
         viewerJs and
         'data.photoCanEdit && options' in viewerJs and
         'data.photoCanDelete && options' in viewerJs)
ck.check('the bin asks first and the viewer goes on to the next photo '
         '(11.3.2)',
         'viewerOptions()' in baseJs and
         "'onEdit': (data) => this.openSlideCard(data)" in baseJs and
         "'onDelete': (data) => this.deleteSlidePhoto(data)" in baseJs and
         "confirm(sprintf('Удалить фотографию «%s»?', linkName))" in baseJs and
         "requestPost('/api/folder/photo/delete'" in baseJs and
         'pendingOpenIndex' in baseJs and
         'openIndex' in folderJs2 and
         'openIndex' in treeJs2 and
         'this.viewerOptions()' in folderJs2 and
         'this.viewerOptions()' in treeJs2)
ck.check('the magnifier with the plus is gone from the viewer bar (11.3.2)',
         'zoom: false' in viewerJs and
         'registerZoomButton' not in viewerJs)
ck.check('the stretched tile is the placeholder of every slide and its '
         'size is in the caption (11.6)',
         "lightbox.addFilter('placeholderSrc'" in viewerJs and
         "if (!itemData.msrc && thumbImg && thumbImg.dataset.thumb)" in
         viewerJs and
         "shownKind = 'миниатюра'" in viewerJs and
         'placeholder.element' in viewerJs and
         'slide.pswpShownSize' in viewerJs)
ck.check('the tile circle selects the photo instead of opening it (11.8)',
         'pointer-events: auto' in cssJs and
         'pointer-events: none' not in cssJs[
             cssJs.index('.photo_tile .photo_check {'):
             cssJs.index('.photo_tile.selectable.selected .photo_check')] and
         'data-name="{name}"' in editTileTpl and
         '<span class="photo_check" data-name="{name}"' in videoEditTpl)
ck.check('весь ряд фото в правке папки отмечается одной птичкой слева '
         '(11.24)',
         'photo_grid photo_edit_rows' in folderTpl2 and
         'id="photo_edit_grid"' in folderTpl2 and
         '.photo_edit_rows {' in cssJs and
         'padding-left: 34px;' in cssJs and
         '.row_check {' in cssJs and
         '.row_check_all {' in cssJs and
         '.row_check_part {' in cssJs and
         'editGridRows()' in folderJs2 and
         'applyRowChecks()' in folderJs2 and
         'onRowSelect(names)' in folderJs2 and
         'attachRowChecks()' in folderJs2 and
         'this.rowCheckResize' in folderJs2 and
         "tick.className = 'row_check'" in folderJs2 and
         'this.applyRowChecks()' in folderJs2 and
         'this.attachRowChecks()' in folderJs2 and
         "tick.classList.add('row_check_all')" in folderJs2 and
         "tick.classList.add('row_check_part')" in folderJs2 and
         "window.addEventListener('resize', this.rowCheckResize)" in
         folderJs2)
ck.check('a warning of the status page deletes its file (17.10.1)',
         'warningDelete' in warnTpl and
         '{index}' in warnTpl and
         'warning_del_btn' in warnTpl and
         'btn_red' in warnTpl and
         "case 'warningDelete':" in statusJs2 and
         'onWarningDelete(evData)' in statusJs2 and
         "requestPost('/api/status/warning/delete'" in statusJs2 and
         '/api/status/warning/delete' in handlersPy and
         'def deleteWarningFile' in albumsPy and
         'def statusWarningDelete' in handlersPy)
ck.check('a dropped keep-alive connection is retried once (21.5.6)',
         'await new Promise((resolve) => setTimeout(resolve, 200))' in uiJs and
         'resp = await fetch(url, opts)' in uiJs)

# ===== 17.12: the window of a task shows its phases and honest bars =====

ck.section('17.12: the task window lists the phases of the work')
taskTpl = open(os.path.join(TPL, 'w_task_window.html'),
               encoding='utf-8').read()
ck.check('the window has the common bar and the list of the phases',
         'task_window_phases' in taskTpl and
         'task_window_bar' in taskTpl and
         'task_window_counts' in taskTpl and
         'task_overall' in taskTpl and
         '.task_window {' in cssJs and
         '.task_window_phases {' in cssJs and
         '.task_phase_bar {' in cssJs and
         '.task_overall {' in cssJs,
         'the window is bigger and has its own list of phases')
ck.check('every phase has its own bar, counters, route and file',
         'function buildPhaseRow' in taskJs and
         'function updatePhaseRow' in taskJs and
         'function updatePhases' in taskJs and
         'function phaseNumbers' in taskJs and
         'function phaseRoute' in taskJs and
         'task_phase_bar' in taskJs and
         "'сейчас: '" in taskJs and
         'box._rows' in taskJs)
ck.check('a running phase never reads 100% in the window',
         'function phasePercent' in taskJs and
         "if (state == 'done')" in taskJs and
         'return 100' in taskJs and
         'Math.min(99,' in taskJs and
         "else if (!finished && percent >= 100)" in taskJs and
         'percent = 99' in taskJs)
ck.check('the common bar tells the time passed, the time left and the '
         'bytes',
         'function overallText' in taskJs and
         'function clockText' in taskJs and
         "'прошло '" in taskJs and
         "'осталось ~'" in taskJs and
         'formatSize(Math.min(bytes,' in taskJs and
         "task['percent']" in taskJs and
         "updatePhases(el, task['phases'] || [])" in taskJs)
ck.check('the message line is hidden when it repeats the phase (17.12)',
         'let runningText' in taskJs and
         'message && message != runningText' in taskJs)
ck.check('the client lock window tells when the site opens itself',
         "task['client'] && task['remaining']" in taskJs and
         'Сайт откроется сам' in taskJs and
         'Страница откроется сама' in taskJs and
         "task['remaining']" in taskJs)
ck.check('the report of a finished task stays in its window (17.15)',
         'task_window_close' in taskTpl and
         '.task_window_close {' in cssJs and
         'Закрыть' in taskTpl and
         'function taskKey' in taskJs and
         'finishedKey' in taskJs and
         'updateWindow(last, false, true)' in taskJs and
         'function elapsedSeconds' in taskJs and
         'длительность: ' in taskJs and
         'Работа закончена' in taskJs and
         "data['last']" in taskJs and
         'stop.style.display = (!finished' in taskJs)
ck.check('the window also tells the duration of the finished work '
         '(17.15)',
         "task['finished']" in taskJs and
         'clockText(elapsedSeconds(task))' in taskJs)
ck.check('an answer fetched before the login is not applied (17.9)',
         'ui.authSeq' in taskJs and
         'seq != ui.authSeq' in taskJs and
         'this.authSeq = 0' in uiJs and
         'this.ui.authSeq += 1' in
         open(os.path.join(JS, 'ModLogin.js'), encoding='utf-8').read() and
         'console.error' in taskJs)
ck.check('an upload stays below 100% until the server stores the file '
         '(17.12)',
         'stillUploading()' in uploadJs and
         'сервер сохраняет файл' in uploadJs and
         'Math.min(row.loaded || 0, row.size)' in uploadJs and
         'if (this.stillUploading() && percent >= 100)' in uploadJs and
         'percent = 99' in uploadJs and
         "Math.min(99," in uploadJs)

# ===== 17.16/17.17: the video path and the "Recently added" page =====

ck.section('17.16/17.17: the video path and the "Recently added" page')
recentJs = open(os.path.join(JS, 'ModRecent.js'), encoding='utf-8').read()
recentTpl = open(os.path.join(TPL, 'mod_recent.html'),
                 encoding='utf-8').read()
recentRowTpl = open(os.path.join(TPL, 'w_recent_folder.html'),
                    encoding='utf-8').read()
recentFileTpl = open(os.path.join(TPL, 'w_recent_file.html'),
                     encoding='utf-8').read()
bodyTpl = open(os.path.join(TPL, 'body.html'), encoding='utf-8').read()
ck.check('the "Recently added" page is a section of its own (17.17)',
         "export class ModRecent" in recentJs and
         "super(ui, 'recent', 'Недавно добавленные')" in recentJs and
         'new ModRecent(this)' in uiJs and
         "import { ModRecent } from './ModRecent.js'" in uiJs and
         'href="#recent"' in bodyTpl and
         'Недавно добавленные' in bodyTpl and
         "'/api/recent'" in recentJs and
         'mod_recent.html' in recentJs)
ck.check('every row of the section has the toggle, the path and the '
         'files (17.17)',
         'recent_toggle' in recentRowTpl and
         'recentToggle' in recentRowTpl and
         '{breadcrumbs_html}' in recentRowTpl and
         '{files_html}' in recentRowTpl and
         '{meta}' in recentRowTpl and
         'recentToggle' in recentJs and
         'querySelectorAll(\'.recent_row\')' in recentJs and
         'href="#recent"' in bodyTpl)
ck.check('a file of the section opens in the usual viewer (17.17)',
         'mklink(\'folder\', args)' in recentJs and
         "args['photo'] = hash" in recentJs and
         "args['video'] = hash" in recentJs and
         '{link}' in recentFileTpl and
         'recent_file_play' in recentFileTpl and
         '.recent_file_img {' in cssJs and
         '.recent_row {' in cssJs)
ck.check('the row of the section tells who added the files and when '
         '(17.17)',
         "row['added']" in recentJs and
         "row['createdByLogin']" in recentJs and
         "file['createdByLogin']" in recentJs and
         'добавлено ' in recentJs)
ck.check('the path of a video in the status page is a chain of links '
         '(17.16)',
         'videoFolderPathHtml' in statusJs and
         "item['breadcrumbs']" in statusJs and
         "tplRender('w_breadcrumbs.html', 'crumb_link'" in statusJs and
         'crumb_sep' in statusJs)
cardTpl = open(os.path.join(TPL, 'w_photo_card.html'),
               encoding='utf-8').read()
cardJs = open(os.path.join(JS, 'PhotoCard.js'), encoding='utf-8').read()
foldersTpl = open(os.path.join(TPL, 'w_info_folders.html'),
                  encoding='utf-8').read()
infoPanelJs2 = open(os.path.join(JS, 'InfoPanel.js'),
                    encoding='utf-8').read()
ck.check('the folders of a file are at the bottom of the "Info" panel '
         '(11.10)',
         'registerFoldersButton' not in viewerJs and
         'folders-button' not in viewerJs and
         'folders_icon' not in open(os.path.join(TPL, 'photo_viewer.html'),
                                    encoding='utf-8').read() and
         not os.path.isfile(os.path.join(JS, 'FoldersPanel.js')) and
         not os.path.isfile(os.path.join(TPL, 'w_folders_panel.html')) and
         'info_panel_folders' in foldersTpl and
         'function loadInfoFolders' in infoPanelJs2 and
         'function foldersBlockHtml' in infoPanelJs2 and
         'loadInfoFolders(provider, fresh, hash, token, kind)' in
         infoPanelJs2 and
         '/api/photo/' in infoPanelJs2 and
         "'/folders'" in infoPanelJs2 and
         'crumb_link_blank' in infoPanelJs2 and
         'Где ещё лежит это ' in infoPanelJs2 and
         'Фотография есть в папках' in infoPanelJs2 and
         'Видео есть в папках' in infoPanelJs2 and
         'Ни в одной папке не упоминается' in infoPanelJs2)
ck.check('every folder of the list is ONE link in a new tab (11.10)',
         'target="_blank"' in open(os.path.join(TPL, 'w_breadcrumbs.html'),
                                   encoding='utf-8').read() and
         'crumb_link_blank' in open(os.path.join(TPL, 'w_breadcrumbs.html'),
                                    encoding='utf-8').read() and
         "mklink('folder'" in infoPanelJs2 and
         '.folders_panel_row .breadcrumb {' in cssJs)
ck.check('the path of the folder list starts with "Альбомы / " (11.10)',
         'function pathLinkHtml' in infoPanelJs2 and
         "const names = ['Альбомы']" in infoPanelJs2 and
         "names.join(' / ')" in infoPanelJs2 and
         "pathLinkHtml(provider, row)" in infoPanelJs2)
ck.check('the card takes input and can move the photo (11.9)',
         "el.addEventListener('focusin', (e) => e.stopPropagation(), true)"
         in cardJs and
         "el.addEventListener('keydown', (e) => e.stopPropagation())"
         in cardJs and
         'onMoveClick' in cardJs and 'onCopyClick' in cardJs and
         "this.ui.requestPost(url, {" in cardJs and
         "'/api/folder/photos/move'" in cardJs and
         'folders_actions' in cardTpl and
         'Перенести в' in cardTpl and
         'overModal' in cardJs and
         '.modal_overlay.fp_over_modal {' in cssJs and
         "document.addEventListener('keydown', this.keyHandler, true)"
         in cardJs)
ck.check('the delete button of a heaviest video is a bin (17.16)',
         'Удалить видео</a>' not in
         open(os.path.join(TPL, 'w_status_video_row.html'),
              encoding='utf-8').read() and
         'videos_top_del' in
         open(os.path.join(TPL, 'w_status_video_row.html'),
              encoding='utf-8').read() and
         '<svg' in
         open(os.path.join(TPL, 'w_status_video_row.html'),
              encoding='utf-8').read() and
         '.videos_top_del {' in cssJs)

# ===== 13.4.3/9.2.1/10.4/24.9: the upload fields, the picker refresh,
# the big photo of the edit mode and the Back button of the browser =====

ck.section('13.4.3/9.2.1/10.4/24.9: upload fields, edit viewer, Back button')
uploadPanelTpl = open(os.path.join(TPL, 'w_upload_panel.html'),
                      encoding='utf-8').read()
editViewerTpl = open(os.path.join(TPL, 'w_edit_viewer.html'),
                     encoding='utf-8').read()
pickerJs = open(os.path.join(JS, 'FolderPicker.js'),
                encoding='utf-8').read()
navJs = open(os.path.join(JS, 'NavLayers.js'), encoding='utf-8').read()
infoPanelJs = open(os.path.join(JS, 'InfoPanel.js'),
                   encoding='utf-8').read()
videoViewerJs = open(os.path.join(JS, 'PhotoViewer_Video.js'),
                     encoding='utf-8').read()
loginJs = open(os.path.join(JS, 'ModLogin.js'), encoding='utf-8').read()
handlersPy = open(os.path.join(ROOT, 'src', 'Ui_HttpHandlers.py'),
                  encoding='utf-8').read()
albumsPy = open(os.path.join(ROOT, 'src', 'Albums.py'),
                encoding='utf-8').read()
ck.check('the upload window has the album name and the folder path '
         '(13.4.3)',
         'upload_fields' in uploadPanelTpl and
         'upload_album_name' in uploadPanelTpl and
         'upload_album_path' in uploadPanelTpl and
         'Название альбома' in uploadPanelTpl and
         'Куда положить папку' in uploadPanelTpl and
         '{album_name}' in uploadPanelTpl and
         '{folder_path}' in uploadPanelTpl and
         "oninput=\"ui.uploader.onAlbumNameInput(this.value)\"" in
         uploadPanelTpl and
         'onclick="ui.uploader.pickFolder()"' in uploadPanelTpl and
         "this.panelText('upload_album_path_text'" in uploadJs)
ck.check('the album name and the path are applied by "Далее" only '
         '(13.4.7)',
         'onAlbumNameInput(value)' in uploadJs and
         'static NAME_DELAY' not in uploadJs and
         'applyAlbumName()' not in uploadJs and
         'applyFolderPath()' not in uploadJs and
         'queueFieldChange(fn)' not in uploadJs and
         'this.fieldsChain' not in uploadJs and
         "this.albumName = String(value || '')" in uploadJs and
         'async finishFolder()' in uploadJs and
         "'/api/folder/update'" in uploadJs and
         "data['name'] = albumName" in uploadJs and
         "data['dateTitle'] = true" in uploadJs and
         "'overModal': true" in uploadJs and
         "'rootSelectable': true" in uploadJs and
         'def uploadAlbumTitle' in albumsPy and
         "albumName=args.get('albumName') or None" in handlersPy and
         'uploadAlbumTitle(albumName)' in albumsPy and
         'folderPathLabel' in uploadJs)
ck.check('the path of the upload reads "Альбомы / Индастриал / Шабаны" '
         '(13.4.3)',
         'export function folderPathLabel' in pickerJs and
         'export async function folderPathLabelFor' in pickerJs and
         "return 'Альбомы' + " not in pickerJs and
         "return 'Альбомы / ' + text" in pickerJs and
         "text = path ? String(path) : ''" in pickerJs and
         "'/api/folders'" in pickerJs)
ck.check('the folder picker shows a just created folder at once (9.2.1)',
         'this.scrollToSelected = true' in pickerJs and
         'scrollSelectedIntoView()' in pickerJs and
         "row.scrollIntoView({'block': 'center'})" in pickerJs and
         'this.scrollSelectedIntoView()' in pickerJs and
         'this.render()' in pickerJs)
ck.check('the big photo of the edit mode: bin on the left, the cross '
         'closes (10.4)',
         'edit_viewer_del' in editViewerTpl and
         'edit_viewer_close' in editViewerTpl and
         '<svg' in editViewerTpl and
         "ui.pushUiEvent('editViewerClose')" in editViewerTpl and
         "case 'editViewerClose':" in folderJs2 and
         'return this.closeEditViewer()' in folderJs2 and
         '.edit_viewer_box .edit_viewer_del {' in cssJs and
         '.edit_viewer_box .edit_viewer_close {' in cssJs and
         cssJs[cssJs.index('.edit_viewer_box .edit_viewer_del {'):
              cssJs.index('.edit_viewer_del:hover')].find('left: 92px') >= 0
         and
         '.edit_viewer_box .edit_viewer_close {\n    right: 8px;' in
         cssJs)
ck.check('the big photo of the edit mode tells the date, the camera and '
         'the sizes (10.4)',
         '{meta_text}' in editViewerTpl and
         '{res_text}' in editViewerTpl and
         'edit_viewer_meta' in editViewerTpl and
         'edit_viewer_res' in editViewerTpl and
         'editViewerResText(data, originalShown)' in folderJs2 and
         'captionMetaText(' in folderJs2 and
         'previewSizeText(data, previewSize)' in folderJs2 and
         'export function previewSizeText' in viewerJs and
         "res.textContent = this.editViewerResText(data, true)" in folderJs2
         and
         "'width': (photo && photo['width']) || 0" in folderJs2 and
         "'dateTaken': (photo && photo['dateTaken']) || ''" in folderJs2 and
         '.edit_viewer_meta,' in cssJs and
         'показано ' in folderJs2 and
         '(оригинал)' in folderJs2)
ck.check('the caption of the edit viewer is a strip under the photo '
         '(10.4)',
         'flex-direction: column' in
         cssJs[cssJs.index('.edit_viewer_box {'):
              cssJs.index('.edit_viewer_img {')] and
         'position: absolute' not in
         cssJs[cssJs.index('.edit_viewer_bar {'):
              cssJs.index('.edit_viewer_name {')] and
         'max-height: 78vh' in
         cssJs[cssJs.index('.edit_viewer_img {'):
              cssJs.index('.edit_viewer_box .edit_viewer_check,')])
ck.check('the layers of the site live in NavLayers (24.9)',
         'export function layerPush' in navJs and
         'export function layerClose' in navJs and
         'export function layerTop' in navJs and
         'history.pushState' in navJs and
         'history.back()' in navJs and
         'pendingBack' in navJs and
         "window.addEventListener('popstate'" in navJs and
         "window.addEventListener('hashchange'" in navJs and
         'function layersCloseAll' in navJs and
         'NavLayers.js' in viewerJs)
ck.check('every layer closes by the Back button of the browser (24.9)',
         "layerPush('viewer'" in viewerJs and
         "pswp.on('destroy', () => layerClose('viewer'))" in viewerJs and
         "layerPush('videoViewer'" in videoViewerJs and
         'close(fromHistory=false)' in videoViewerJs and
         "layerClose('videoViewer')" in videoViewerJs and
         "layerPush('photoCard'" in cardJs and
         'close(fromHistory=false)' in cardJs and
         "layerClose('photoCard')" in cardJs and
         "layerPush('infoPanel'" in infoPanelJs and
         'closeInfoPanel(fromHistory=false)' in infoPanelJs and
         "layerPush('folderPicker'" in pickerJs and
         'finish(result, fromHistory=false)' in pickerJs and
         "layerPush('editViewer'" in folderJs2 and
         'closeEditViewer(resume=true, fromHistory=false)' in folderJs2 and
         'if (wasOpen && !fromHistory)' in folderJs2)
ck.check('a page change closes the layers and the login form stays out '
         'of the history (24.9)',
         'redirect(url, replace=false)' in uiJs and
         'window.location.replace(link)' in uiJs and
         'this.ui.redirect(this.ui.loginTarget(), true)' in loginJs and
         'this.ui.redirect("login", true)' in loginJs and
         'const href = link.getAttribute(\'href\') || \'\'' in viewerJs and
         "try { pswp.close() } catch (err) {}\n                if (href)"
         not in viewerJs and
         "window.location.hash = href" in viewerJs)

# ===== 13.4.4/11.2/11.11/13.4.5/24.10: hashes, captions, columns,
# the picker priority, "Далее" and the spinner of a slow network =====

ck.section('13.4.4/11.2/11.11/24.10: hashes, captions, columns, "Далее"')
captionJs = open(os.path.join(JS, 'Caption.js'), encoding='utf-8').read()
busyJs = open(os.path.join(JS, 'Busy.js'), encoding='utf-8').read()
busyTpl = open(os.path.join(TPL, 'w_busy.html'), encoding='utf-8').read()
treeJs3 = open(os.path.join(JS, 'ModAlbumTree.js'),
               encoding='utf-8').read()
photoTileTpl = open(os.path.join(TPL, 'w_photo_tile.html'),
                    encoding='utf-8').read()
videoTileTpl = open(os.path.join(TPL, 'w_video_tile.html'),
                    encoding='utf-8').read()
shareJs = open(os.path.join(JS, 'Share.js'), encoding='utf-8').read()
optionsPy = open(os.path.join(ROOT, 'src', 'Options.py'),
                 encoding='utf-8').read()
userPy = open(os.path.join(ROOT, 'src', 'Users_User.py'),
              encoding='utf-8').read()
commonJs = open(os.path.join(JS, 'common.js'), encoding='utf-8').read()
ck.check('a file the storage already has is only linked (13.4.4)',
         'function fileSha256(file, maxBytes=64000000)' in commonJs and
         "subtle.digest('SHA-256', buffer)" in commonJs and
         "row.hash = await fileSha256(file)" in uploadJs and
         "if (row.hash)" in uploadJs and
         "params['hash'] = row.hash" in uploadJs and
         "check['duplicate'] && check['hash']" in uploadJs and
         "'/api/folder/photo/link'" in uploadJs and
         'linkParams(file, hash)' in uploadJs and
         'async linkRow(index, hash)' in uploadJs and
         'уже есть — ссылка создана' in uploadJs and
         'def photoLink' in handlersPy and
         'def linkBlob' in open(os.path.join(ROOT, 'src', 'Album.py'),
                                encoding='utf-8').read() and
         'def linkMedia' in albumsPy and
         'def linkDateMedia' in albumsPy and
         '/api/folder/photo/link' in handlersPy and
         "duplicate = True" in handlersPy)
ck.check('the camera name is "Olympus XZ-1" (11.2)',
         'export function cameraLabel(make, model)' in captionJs and
         'function makeLabel(make)' in captionJs and
         "return brand + ' ' + name" in captionJs and
         "if (name.toLowerCase().startsWith(brand.toLowerCase()))" in
         captionJs and
         'export function captionMetaText(dateIso, make, model)' in
         captionJs and
         'export function fmtShortDate(iso)' in captionJs and
         "from './Caption.js'" in viewerJs and
         'cameraLabel(info[\'cameraMake\'], info[\'cameraModel\'])' in
         infoPanelJs and
         "'camera': escapeHtml(cameraLabel(photo['cameraMake']," in folderJs2 and
         "'camera': escapeHtml(cameraLabel(photo['cameraMake']," in treeJs3 and
         "'camera': escapeHtml(cameraLabel(photo.cameraMake," in shareJs)
ck.check('a tile of a photo or of a video has its caption under it '
         '(11.2)',
         'export function tileCaption(row, withAuthor=true)' in captionJs and
         'export function assignTileCaption(tpl, row, withAuthor=true)' in
         captionJs and
         'START BLOCK: caption' in photoTileTpl and
         'photo_caption_meta' in photoTileTpl and
         'photo_caption_author' in photoTileTpl and
         'START BLOCK: caption' in videoTileTpl and
         'photo_caption_meta' in videoTileTpl and
         'photo_caption_author' in videoTileTpl and
         'video_name' not in videoTileTpl and
         'video_size' not in videoTileTpl and
         'assignTileCaption(tpl, photo)' in folderJs2 and
         'assignTileCaption(tpl, photo)' in treeJs3 and
         'assignTileCaption(tpl, photo, false)' in shareJs and
         'assignTileCaption(tpl, row, !provider.sharePage)' in videoViewerJs and
         "'createdByLogin': s.albums.userLogin(" in
         open(os.path.join(ROOT, 'src', 'Album_Presenter.py'),
              encoding='utf-8').read() and
         '.photo_frame {' in cssJs and
         '.photo_caption {' in cssJs and
         '.photo_caption_meta,' in cssJs)
ck.check('the caption of a tile never shows the name of the file (11.2)',
         'photo_caption_name' not in photoTileTpl and
         'photo_caption_name' not in videoTileTpl and
         "caption['name']" not in captionJs and
         'и ещё' not in photoTileTpl)
ck.check('the folder cards show 1, 2 or 3 columns (11.11)',
         'album_cols_{cols}' in open(os.path.join(TPL,
                                                  'mod_album_tree.html'),
                                     encoding='utf-8').read() and
         'folder_cols' in open(os.path.join(TPL, 'mod_album_tree.html'),
                               encoding='utf-8').read() and
         "ui.pushUiEvent('folderColumns'" in
         open(os.path.join(TPL, 'mod_album_tree.html'),
              encoding='utf-8').read() and
         'columns()' in treeJs3 and
         'syncColumns()' in treeJs3 and
         'onFolderColumns(evData={})' in treeJs3 and
         "case 'folderColumns':" in treeJs3 and
         "'cols': this.columns()" in treeJs3 and
         '.album_list.album_cols_1 {' in cssJs and
         '.album_list.album_cols_2 {' in cssJs and
         '.album_list.album_cols_3 {' in cssJs and
         '.cols_btn {' in cssJs)
ck.check('the columns of the folder cards belong to the browser, not to '
         'the user (11.11)',
         "COLUMNS_KEY = 'pa_album_columns'" in treeJs3 and
         'window.localStorage.getItem(' in treeJs3 and
         'window.localStorage.setItem(ModAlbumTree.COLUMNS_KEY' in treeJs3 and
         '/api/user/columns' not in treeJs3 and
         'album_columns' not in optionsPy and
         'albumColumns' not in userPy and
         'userColumns' not in handlersPy and
         '/api/user/columns' not in handlersPy)
ck.check('the folder picker takes the channel from the upload (13.4.4)',
         'pauseForPicker()' in uploadJs and
         'resumeAfterPicker()' in uploadJs and
         'this.pauseForPicker()' in uploadJs and
         'this.resumeAfterPicker()' in uploadJs and
         'while (this.pauseCount > 0)' in uploadJs and
         "row.paused && err && err.errCode == 'aborted'" in uploadJs and
         'this.pending.unshift(index)' in uploadJs and
         "'title': 'Куда положить папку'" in uploadJs)
ck.check('"Далее" moves the temporary folder to the chosen place and '
         'name (13.4.7)',
         '>Далее</a>' in uploadPanelTpl and
         "onclick=\"ui.uploader.onNext()\"" in uploadPanelTpl and
         'Закрыть</a>' not in uploadPanelTpl and
         'async onNext()' in uploadJs and
         'path = await this.finishFolder()' in uploadJs and
         'async finishFolder()' in uploadJs and
         'this.panelError(err && err.message ? err.message : String(err))'
         in uploadJs and
         'Ещё раз' not in uploadJs)
ck.check('a slow network shows the spinner (24.10)',
         'export function busyStart' in busyJs and
         'export function busyEnd' in busyJs and
         'export function busyShown' in busyJs and
         'busy_spinner' in busyTpl and
         'busy_ring' in busyTpl and
         "state.provider.tplOpen('w_busy.html')" in busyJs and
         "import { busyEnd, busyStart } from './Busy.js'" in uiJs and
         'static BUSY_DELAY = 250' in uiJs and
         'busyStart(this, Ui.BUSY_DELAY)' in uiJs and
         'busyStart(this, Ui.BUSY_DELAY)' in uiJs and
         'this.requestRaw(url, opts)' in uiJs and
         'this.renderSeq' in uiJs and
         'contentSetPage(seq, html)' in uiJs and
         '.busy_spinner {' in cssJs and
         '@keyframes busy_spin' in cssJs and
         'body.busy {' in cssJs and
         "import { busyEnd, busyStart } from './Busy.js'" in shareJs and
         'busyStart(this, 250)' in shareJs)

# ===== 11.12/11.11/13.4.6: the link of a photo, the columns of the cards,
# the folder of the upload is made once =====

ck.section('11.12/13.4.6: the link of a photo, the folder of the upload')
baseJs = open(os.path.join(JS, 'ModuleBase.js'), encoding='utf-8').read()
loginJs2 = open(os.path.join(JS, 'ModLogin.js'), encoding='utf-8').read()
viewerTpl4 = open(os.path.join(TPL, 'photo_viewer.html'),
                  encoding='utf-8').read()
ck.check('the viewer copies the link of the photo in this folder (11.12)',
         'START BLOCK: link_icon' in viewerTpl4 and
         'link_icon' in viewerJs and
         'export function registerLinkButton(lightbox, pswp, provider, ' \
         'options)' in viewerJs and
         "name: 'link-button'" in viewerJs and
         'registerLinkButton(lightbox, pswp, provider, options)' in viewerJs and
         'copyToClipboard(url)' in viewerJs and
         'Скопировано в буфер обмена' in viewerJs and
         'if (!options || !options.photoLink || (provider && ' \
         'provider.sharePage))' in viewerJs and
         "'photoLink': (hash, path) =>" in baseJs and
         'this.slideLinkUrl(hash, path || this.path || \'\')' in baseJs and
         'slideLinkUrl(hash, path=null)' in baseJs and
         "(path === null || path === undefined) ?" in baseJs and
         "'photo': hash})" in baseJs and
         # 19.10: the link is built from the public address of the site
         'return sitePageBase() + hashPath' in baseJs)
ck.check('a link opened without a login comes back after the login '
         '(24.11)',
         'redirectLogin()' in uiJs and
         'this.loginReturn' in uiJs and
         'loginTarget()' in uiJs and
         'this.redirectLogin()' in uiJs and
         'if (target && target != \'login\'' in uiJs and
         'this.ui.redirect(this.ui.loginTarget(), true)' in loginJs2 and
         'this.loginReturn = target' in uiJs)
ck.check('the folder cards keep one design in 1, 2 and 3 columns (11.11)',
         'grid-template-columns: 33.33%;' in cssJs and
         'grid-template-columns: 33.33% 33.33%;' in cssJs and
         'grid-template-columns: 33.33% 33.33% 33.33%;' in cssJs and
         'flex-direction: column' not in
         cssJs[cssJs.index('.album_list.album_cols_1 {'):
               cssJs.index('.album_card {')] and
         '.album_list.album_cols_2 {' in cssJs and
         '.album_list.album_cols_3 {' in cssJs and
         '@media (min-width: 700px)' in cssJs and
         '@media (max-width: 699px)' in cssJs)
ck.check('the upload goes into a temporary folder of the root, made once '
         '(13.4.6, 13.4.7)',
         'async ensureFolder()' in uploadJs and
         'await this.ensureFolder()' in uploadJs and
         "static TEMP_PREFIX = '_временно_'" in uploadJs and
         'tempTitle()' in uploadJs and
         "'parentPath': '', 'name': this.tempTitle()" in uploadJs and
         'async dropEmptyFolder()' in uploadJs and
         "requestPost('/api/folder/delete'" in uploadJs and
         'createDateAlbum' not in uploadJs and
         'firstFileParams' not in uploadJs and
         "return {'path': this.targetPath, 'name': file.name}" in uploadJs and
         "data.get('dateTitle')" in handlersPy and
         's.albums.defaultTitle()' in handlersPy)

# ===== 11.12/11.13: two copy buttons (the page of the site and the file
# itself) in the photo and in the video viewer =====

ck.section('11.12/11.13: the two copy buttons')
viewerTpl5 = open(os.path.join(TPL, 'photo_viewer.html'),
                  encoding='utf-8').read()
commonJs2 = open(os.path.join(JS, 'common.js'), encoding='utf-8').read()
videoJs2 = open(os.path.join(JS, 'PhotoViewer_Video.js'),
                encoding='utf-8').read()
ck.check('the clipboard keeps the focus while copying (11.12)',
         'const holdFocus = (e) => e.stopPropagation()' in commonJs2 and
         "document.addEventListener('focusin', holdFocus, true)" in commonJs2 and
         "document.removeEventListener('focusin', holdFocus, true)" in
         commonJs2 and
         'area.focus()' in commonJs2 and
         'trapFocus' in commonJs2 and
         'navigator.clipboard && window.isSecureContext' in commonJs2)
ck.check('the photo viewer has both copy buttons (11.12/11.13)',
         'START BLOCK: link_icon' in viewerTpl5 and
         'START BLOCK: blob_icon' in viewerTpl5 and
         'folders_icon' not in viewerTpl5 and
         'registerLinkButton(lightbox, pswp, provider, options)' in viewerJs and
         'registerBlobLinkButton(lightbox, pswp, provider)' in viewerJs and
         "name: 'link-button'" in viewerJs and
         "name: 'blob-link-button'" in viewerJs and
         'export function blobAddress(data)' in viewerJs and
         "itemData['blobUrl'] = linkEl.dataset.photoBlob || ''" in viewerJs and
         'export function copyLinkOrShow(url, title, el=null)' in viewerJs and
         'return siteOrigin() + blobUrl' in viewerJs and
         'data-photo-blob="{blobUrl}"' in open(
             os.path.join(TPL, 'w_photo_tile.html'), encoding='utf-8').read() and
         "'blobUrl': escapeHtml(photo['blobUrl'] || '')" in folderJs2 and
         "'blobUrl': escapeHtml(photo['blobUrl'] || '')" in treeJs3 and
         'window.prompt(title, url)' in viewerJs)
ck.check('the video viewer has both copy buttons (11.12/11.13)',
         'START BLOCK: link_btn' in viewerTpl5 and
         'START BLOCK: blob_btn' in viewerTpl5 and
         'video_viewer_link' in viewerTpl5 and
         'video_viewer_blob' in viewerTpl5 and
         'export function videoSiteAddress(item)' in videoJs2 and
         'export function videoBlobAddress(item)' in videoJs2 and
         "mklink('folder', {'path': path, 'video': item.hash})" in videoJs2 and
         'return siteOrigin() + blobUrl' in videoJs2 and
         "'blobUrl': row['blobUrl'] || ''" in videoJs2 and
         "'folderPath': folderPath || firstFolder" in videoJs2 and
         'if (!(provider && provider.sharePage)) {' in videoJs2 and
         'const url = videoSiteAddress(item)' in videoJs2 and
         'const url = videoBlobAddress(item)' in videoJs2)
ck.check('the server answers the direct address of a blob (11.13)',
         'setReqHandler("GET", "/photos/{name}", s.photoAddress,' in handlersPy
         and 'retJson=False)' in handlersPy and
         "'/photos/{name}'" in handlersPy and
         "cacheControl='public, max-age=31536000, immutable'" in handlersPy and
         "'blobUrl': '/photos/%s' % blobName," in
         open(os.path.join(ROOT, 'src', 'Album_Presenter.py'),
              encoding='utf-8').read())

# ===== 11.13/11.14/12.8/12.9: the video address of the Status page, the
# Del key of the photo viewer, the line and the full screen of the video =====

ck.section('11.13/11.14/12.8/12.9: video rows, Del, the video bar, F')
summaryPy = open(os.path.join(ROOT, 'src', 'Albums_Summary.py'),
                 encoding='utf-8').read()
blobsPy = open(os.path.join(ROOT, 'src', 'Albums_Blobs.py'),
               encoding='utf-8').read()
ck.check('a video row of the Status page carries its direct address',
         "'blobUrl': '/photos/%s' % blobName," in summaryPy and
         "'url': '/api/media/%s' % hash," in summaryPy and
         "'codec': meta.get('codec')," in summaryPy and
         "'container': s.blobs.videoContainer(meta, ext)," in summaryPy and
         "'width': meta.get('width')," in summaryPy and
         "'dateRecorded': info.get('dateRecorded')," in summaryPy and
         'rows.append(s.videoRow(hash, blobName, meta, size))' in summaryPy)
ck.check('an empty address is never copied as a silent success (11.13)',
         "const url = videoBlobAddress(item)" in videoJs2 and
         "const url = videoSiteAddress(item)" in videoJs2 and
         videoJs2.count("notify('Не удалось скопировать ссылку')") == 2 and
         "if (url)\n                    copyLinkOrShow(url, 'Адрес файла:'," \
         " this.blobLink)" in
         videoJs2)
ck.check('the Del key deletes the photo of the viewer (11.14)',
         "if (key != 'Delete')" in viewerJs and
         'pswp.on(\'keydown\', (ev) => {' in viewerJs and
         'options.onDelete(slideViewData(pswp, slide))' in viewerJs and
         'data.photoCanDelete && options &&' in viewerJs)
ck.check('the video bar names the date, the container, the codec and the '
         'size (12.8)',
         'export function codecLabel(codec)' in videoJs2 and
         'export function containerLabel(container)' in videoJs2 and
         'export function videoMetaText(item)' in videoJs2 and
         "'h264': 'H.264', 'hevc': 'H.265'" in videoJs2 and
         "'codec': row['codec'] || ''," in videoJs2 and
         "'container': row['container'] || ''," in videoJs2 and
         "'width': row['width'] || 0," in videoJs2 and
         'this.captionMeta.textContent = metaLine' in videoJs2 and
         'tpl.assign(\'video_meta\')' in videoJs2 and
         'START BLOCK: video_meta' in viewerTpl5 and
         'START BLOCK: caption_meta -->\n            <span class="video' not in
         viewerTpl5 and
         "'container': s.blobs.videoContainer(meta, ext)," not in
         open(os.path.join(ROOT, 'src', 'Album_Presenter.py'),
              encoding='utf-8').read() and
         "row['container'] = s.blobs.videoContainer(meta, ext)" in
         open(os.path.join(ROOT, 'src', 'Album_Presenter.py'),
              encoding='utf-8').read() and
         'def videoContainer(meta, ext=\'\'):' in blobsPy)
ck.check('the video bar shows its line: the block name is not reused (12.8)',
         'START BLOCK: video_meta' in viewerTpl5 and
         'id="video_viewer_caption_meta"' in viewerTpl5 and
         'tpl.assign(\'caption_meta\')' not in
         videoJs2.split('function videoViewerHtml')[1].split('\n}\n')[0])
ck.check('F switches the video viewer to the full screen (12.9)',
         "key == 'f' || key == 'F'" in videoJs2 and
         'this.toggleFullscreen()' in videoJs2 and
         'toggleFullscreen(force) {' in videoJs2 and
         'el.requestFullscreen || el.webkitRequestFullscreen' in videoJs2 and
         'document.exitFullscreen()' in videoJs2 and
         'if (document.fullscreenElement) {' in videoJs2 and
         'tabindex="-1"' in viewerTpl5 and
         'this.el.focus()' in videoJs2)

# ===== 12.10: the block «Конвертация видео» and the viewer line =====

ck.section('12.10: the video conversion block')
statusJs2 = open(os.path.join(JS, 'ModStatus.js'), encoding='utf-8').read()
statusTpl2 = open(os.path.join(TPL, 'mod_status.html'),
                  encoding='utf-8').read()
convTpl = open(os.path.join(TPL, 'w_status_videoconvert.html'),
               encoding='utf-8').read()
curTpl = open(os.path.join(TPL, 'w_status_convert_current.html'),
              encoding='utf-8').read()
rowTpl = open(os.path.join(TPL, 'w_status_convert_row.html'),
              encoding='utf-8').read()
commonJs3 = open(os.path.join(JS, 'common.js'), encoding='utf-8').read()
ck.check('12.10: the status page has the block of the conversion (2.7)',
         'id="status_videoconvert_block"' in statusTpl2 and
         'id="status_videoconvert_head"' in statusTpl2 and
         'id="status_videoconvert_log"' in statusTpl2 and
         'Конвертация видео' in statusTpl2 and
         "this.renderVideoConvert(state['videoConvert'] || null)" in
         statusJs2 and
         'renderVideoConvert(convert) {' in statusJs2)
ck.check('12.10: the block shows the bars, the file and the buttons (2.7)',
         'START BLOCK: stop_btn' in convTpl and
         'START BLOCK: start_btn' in convTpl and
         'status_videoconvert_stop' in convTpl and
         'status_videoconvert_start' in convTpl and
         'convert_bar_fill' in convTpl and
         'START BLOCK: current' in convTpl and
         'START BLOCK: log' not in convTpl and
         'convert_current' in curTpl and
         'percent_bar' in curTpl and
         'convert_row' in rowTpl and
         'kind_class' in rowTpl)
ck.check('12.10: the log is appended line by line and keeps the scroll '
         '(29.12)',
         'renderConvertLog(convert) {' in statusJs2 and
         "el.insertAdjacentHTML('beforeend', this.convertLogHtml(row))" in
         statusJs2 and
         "const runKey = String(convert['started'] || '')" in statusJs2 and
         'this.convertLogRun = runKey' in statusJs2 and
         'if (last && first > last + 1) {' in statusJs2 and
         'el.scrollTop = el.scrollHeight' in statusJs2 and
         'head.dataset.signature !== signature' in statusJs2 and
         'el.innerHTML = tpl.result()' not in
         statusJs2.split('renderVideoConvert(convert) {')[1].split(
             '// 29.12: the log of the run')[0] and
         "файлов к конвертации: %d, готово %d" in statusJs2)
ck.check('12.10: the ✕ and ▶ buttons call the API (2.10)',
         "case 'videoConvertStart':" in statusJs2 and
         "case 'videoConvertStop':" in statusJs2 and
         "onVideoConvertStart() {" in statusJs2 and
         "onVideoConvertStop() {" in statusJs2 and
         "this.runOperation('/api/status/videoconvert'," in statusJs2 and
         "{'action': 'start'}" in statusJs2 and
         "{'action': 'stop'}" in statusJs2)
ck.check('29.12: «Запустить конвертацию» and no bar after the run is over',
         'START BLOCK: bar' in convTpl and
         '{start_text}' in convTpl and
         "start_text': stopped ? 'Продолжить' :" in statusJs2.replace(
             '"start_text"', "'start_text'") and
         'Запустить конвертацию' in statusJs2 and
         "const stopped = !running && convert['state'] == 'stopped' &&" in
         statusJs2 and
         'if (running || stopped)' in statusJs2 and
         "tpl.assign('bar')" in statusJs2 and
         'percent_bar' in statusJs2)
ck.check('12.10: the block tells the state, the sizes and the speed',
         'convertStateText(convert) {' in statusJs2 and
         'convertTotalsText(convert) {' in statusJs2 and
         'convertCurrentHtml(current) {' in statusJs2 and
         'convertLogHtml(row) {' in statusJs2 and
         "sprintf('скорость %.2f\u00d7', current['speed'])" in statusJs2 and
         "formatSize(totals['bytesBefore'] || 0)" in statusJs2 and
         'function fmtTime(timestamp) {' in commonJs3)
ck.check('12.10: the block is hidden where the feature is off (2.11)',
         "if (!convert || !convert['enabled'] || !convert['serverRole']) {" in
         statusJs2 and
         "box.style.display = 'none'" in statusJs2 and
         'Конвертация видео идёт только на сервере' in statusJs2 and
         'Конвертация видео недоступна: нет ffmpeg' in statusJs2)
ck.check('12.10: the video viewer asks the state once and writes the line '
         '(2.9)',
         'id="video_viewer_error_convert"' in viewerTpl5 and
         "this.errorConvert = $$('video_viewer_error_convert')" in videoJs2
         and
         'loadConvertState(item) {' in videoJs2 and
         "/api/videoconvert/state?hash=" in videoJs2 and
         'this.loadConvertState(this.items[this.index])' in videoJs2 and
         'this.errorConvert.textContent = text' in videoJs2 and
         'setInterval' not in videoJs2)

# ===== 29.12: the button «Удалить все видео» of the client =====

ck.section('29.12: the button «Удалить все видео»')
deleteBody = ''
if 'onDeleteAllVideos() {' in statusJs2:
    deleteBody = statusJs2.split('onDeleteAllVideos() {', 1)[1]
    deleteBody = deleteBody.split('\n    }', 1)[0]
ck.check('29.12: the button sits in the "Storage" block, client role only',
         'START BLOCK: delete_videos' in statusTpl2 and
         'id="status_delete_videos"' in statusTpl2 and
         'Удалить все видео' in statusTpl2 and
         statusTpl2.index('id="status_delete_videos"') >
         statusTpl2.index('<div class="section_title">Хранилище</div>') and
         statusTpl2.index('id="status_delete_videos"') <
         statusTpl2.index('id="status_warnings"') and
         "tpl.assign('delete_videos')" in statusJs2 and
         "if (this.syncIsClient())" in
         statusJs2.split("tpl.assign('delete_videos')", 1)[0][-120:])
ck.check('29.12: the deletion asks the owner twice before it posts',
         "case 'deleteAllVideos':" in statusJs2 and
         "return this.onDeleteAllVideos()" in statusJs2 and
         deleteBody.count('confirm(') == 2 and
         "'/api/status/videos/delete'" in deleteBody and
         'if (!this.syncIsClient())' in deleteBody and
         deleteBody.index('confirm(') <
         deleteBody.index("'/api/status/videos/delete'"))

# ===== 19.10: the public address of the site in the copied links =====

ck.section('19.10: the public address of the site')
commonJs4 = open(os.path.join(JS, 'common.js'), encoding='utf-8').read()
uiJs4 = open(os.path.join(JS, 'Ui.js'), encoding='utf-8').read()
modBaseJs = open(os.path.join(JS, 'ModuleBase.js'), encoding='utf-8').read()
treeJs = open(os.path.join(JS, 'ModAlbumTree.js'), encoding='utf-8').read()
folderJs = open(os.path.join(JS, 'ModFolder.js'), encoding='utf-8').read()
viewerJs = open(os.path.join(JS, 'PhotoViewer.js'), encoding='utf-8').read()
videoJs3 = open(os.path.join(JS, 'PhotoViewer_Video.js'),
                encoding='utf-8').read()
ck.check('19.10: the pages take the public address from the setup',
         'function setSiteUrl(url) {' in commonJs4 and
         'function siteOrigin() {' in commonJs4 and
         'function sitePageBase() {' in commonJs4 and
         'return sitePublicUrl || window.location.origin' in commonJs4 and
         "setSiteUrl(this.config['publicUrl'])" in uiJs4 and
         'publicUrl' in uiJs4)
ck.check('19.10: every copied link is built from the public address',
         'return sitePageBase() + hashPath' in modBaseJs and
         'siteOrigin() +\n                (resp[\'link\']' in treeJs and
         "siteOrigin() + '/s/' +" in folderJs and
         'return siteOrigin() + blobUrl' in viewerJs and
         'return siteSitePlaceholder' not in videoJs3 and
         'return siteOrigin() + blobUrl' in videoJs3 and
         'return sitePageBase() +' in videoJs3 and
         'window.location.origin +' not in viewerJs and
         'window.location.origin +' not in videoJs3 and
         'window.location.origin +' not in modBaseJs and
         'window.location.origin +' not in treeJs and
         'window.location.origin +' not in folderJs)

# ===== 11.15: авто листание фото в просмотрщике =====

ck.section('11.15: автолистание фото в просмотрщике')
viewerJsAuto = open(os.path.join(JS, 'PhotoViewer.js'),
                    encoding='utf-8').read()
viewerTplAuto = open(os.path.join(TPL, 'photo_viewer.html'),
                     encoding='utf-8').read()
cssAuto = open(os.path.join(WWW, 'css', 'ui.css'), encoding='utf-8').read()
ck.check('11.15: у просмотрщика есть круглая кнопка автолистания и список '
         'интервалов 2/5/10 сек/нет',
         'START BLOCK: autoplay_icon' in viewerTplAuto and
         'START BLOCK: autoplay_menu' in viewerTplAuto and
         'viewer_circle viewer_autoplay_circle' in viewerTplAuto and
         'data-seconds="2">2 сек' in viewerTplAuto and
         'data-seconds="5">5 сек' in viewerTplAuto and
         'data-seconds="10">10 сек' in viewerTplAuto and
         'data-seconds="0">нет' in viewerTplAuto and
         "'autoplay_icon'" in viewerJsAuto and
         "'autoplay_menu'" in viewerJsAuto and
         'export function registerAutoplayButton' in viewerJsAuto and
         "name: 'autoplay-button'" in viewerJsAuto and
         'order: 15' in viewerJsAuto and
         'registerAutoplayButton(lightbox, pswp, provider)' in
         viewerJsAuto)
ck.check('11.15: автолистание выключено по умолчанию и листает само '
         'вправо по таймеру',
         'pswp.autoplaySeconds = 0' in viewerJsAuto and
         'export function autoplayDelay' in viewerJsAuto and
         'export function autoplayRestart' in viewerJsAuto and
         'export function autoplayStop' in viewerJsAuto and
         'export function autoplaySet' in viewerJsAuto and
         'clearTimeout(pswp.autoplayTimer)' in viewerJsAuto and
         'pswp.autoplayTimer = setTimeout(' in viewerJsAuto and
         'pswp.next()' in viewerJsAuto and
         "pswp.on('change', () => autoplayMenuShow(pswp, false))" in
         viewerJsAuto and
         'autoplayStop(pswp)' in viewerJsAuto and
         "document.addEventListener('visibilitychange', onVisibility)" in
         viewerJsAuto and
         'document.hidden' in viewerJsAuto)
ck.check('11.15: список интервалов лежит в корне просмотрщика и '
         'показывает выбранный интервал',
         'const menu = holder.firstElementChild' in viewerJsAuto and
         'root.appendChild(menu)' in viewerJsAuto and
         "menu.classList.add('pswp__hide-on-close')" in viewerJsAuto and
         '.style.display = show ?' in viewerJsAuto and
         'export function autoplayMenuShow' in viewerJsAuto and
         'export function syncAutoplayButton' in viewerJsAuto and
         "item.getAttribute('data-seconds')" in viewerJsAuto and
         '.viewer_autoplay_on .viewer_autoplay_circle {' in cssAuto and
         '.viewer_autoplay_menu {' in cssAuto and
         '.viewer_autoplay_item_on {' in cssAuto and
         '.pswp .viewer_autoplay_menu.pswp__hide-on-close {' in cssAuto)

# ===== 11.16/12.12: клавиатура просмотрщиков =====

ck.section('11.16: клавиатура просмотрщика фото и стрелки в видео')
viewerJsKeys = open(os.path.join(JS, 'PhotoViewer.js'),
                    encoding='utf-8').read()
videoJsKeys = open(os.path.join(JS, 'PhotoViewer_Video.js'),
                   encoding='utf-8').read()
ck.check('11.16: +/- меняют масштаб, стрелки двигают увеличенное фото, '
         'F — полный экран',
         'export function zoomSlideBy' in viewerJsKeys and
         'export function panSlideBy' in viewerJsKeys and
         'export function toggleViewerFullscreen' in viewerJsKeys and
         'export function registerKeyboardControls' in viewerJsKeys and
         "key == '+' || key == '='" in viewerJsKeys and
         "key == '-' || key == '_'" in viewerJsKeys and
         "key == 'f' || key == 'F'" in viewerJsKeys and
         "key == 'ArrowLeft'" in viewerJsKeys and
         'slide.zoomTo(next, null, 200)' in viewerJsKeys and
         'slide.panTo(slide.pan.x, slide.pan.y)' in viewerJsKeys and
         'document.fullscreenElement' in viewerJsKeys and
         'if (panSlideBy(pswp, dx, dy))' in viewerJsKeys and
         'registerKeyboardControls(lightbox, pswp, provider)' in
         viewerJsKeys)
ck.check('11.16: * вписывает фото в экран, / показывает пиксель в пиксель '
         '(1:1), и после * стрелки снова листают фото',
         'export function fitSlide(pswp)' in viewerJsKeys and
         'export function actualSizeSlide(pswp)' in viewerJsKeys and
         'const fit = levels.fit || levels.initial || 1' in viewerJsKeys and
         'slide.zoomTo(fit, null, 200)' in viewerJsKeys and
         'const next = Math.min(1, max)' in viewerJsKeys and
         "if (key == '*' || e.code == 'NumpadMultiply' ||" in viewerJsKeys and
         "(e.code == 'Digit8' && e.shiftKey))" in viewerJsKeys and
         'fitSlide(pswp)' in viewerJsKeys and
         "if (key == '/' || e.code == 'Slash' || "
         "e.code == 'NumpadDivide')" in viewerJsKeys and
         'actualSizeSlide(pswp)' in viewerJsKeys and
         # the arrows pan only a photo that is bigger than the screen:
         # after "*" the photo fits, so they switch the photos again
         '!(slide.currZoomLevel > slide.zoomLevels.fit)' in viewerJsKeys)
videoOnKey = ''
if 'this.onKey = (e) => {' in videoJsKeys:
    videoOnKey = videoJsKeys.split('this.onKey = (e) => {', 1)[1]
    videoOnKey = videoOnKey.split(
        "document.addEventListener('keydown', this.onKey)", 1)[0]
ck.check('12.12: в видео стрелки двигают позицию (полосу прокрутки), '
         'а не переключают видео',
         'const SEEK_SECONDS = 5' in videoJsKeys and
         'seekBy(seconds) {' in videoJsKeys and
         'video.currentTime = time' in videoJsKeys and
         "this.seekBy(-SEEK_SECONDS)" in videoOnKey and
         'this.seekBy(SEEK_SECONDS)' in videoOnKey and
         'this.prev()' not in videoOnKey and
         'this.next()' not in videoOnKey and
         "$$('video_nav_left')" in videoJsKeys and
         "$$('video_nav_right')" in videoJsKeys)

# ===== 11.17: копирование фото в другую папку из просмотрщика =====

ck.section('11.17: копирование фото в другую папку из просмотрщика')
modBaseJs2 = open(os.path.join(JS, 'ModuleBase.js'),
                  encoding='utf-8').read()
ck.check('11.17: круглая кнопка копирования в папку есть в просмотрщике',
         'START BLOCK: copy_icon' in viewerTplAuto and
         'export function registerCopyButton' in viewerJsKeys and
         "provider.tplRender('photo_viewer.html', 'copy_icon')" in
         viewerJsKeys and
         "name: 'copy-button'" in viewerJsKeys and
         "'onCopyToFolder': (data) => this.copySlidePhoto(data)" in
         modBaseJs2 and
         'registerCopyButton(lightbox, pswp, provider, options)' in
         viewerJsKeys and
         'provider && provider.sharePage' in viewerJsKeys)
ck.check('11.17: виджет выбора папки открывается поверх просмотрщика и '
         'фото копируется в выбранную папку',
         'async copySlidePhoto(data) {' in modBaseJs2 and
         "'overModal': true" in modBaseJs2 and
         'holdViewerInput(() => picker.finish(null))' in modBaseJs2 and
         "'/api/folder/photos/copy'" in modBaseJs2 and
         'export function holdViewerInput' in viewerJsKeys and
         "document.addEventListener('keydown', onKey, true)" in
         viewerJsKeys and
         "document.addEventListener('focusin', onFocus, true)" in
         viewerJsKeys and
         'import { FolderPicker } from' in modBaseJs2)

# ===== 9.2.1/11.20: скролл в виджете папок и строка статуса =====

ck.section('9.2.1/11.20: скролл виджета папок и строка статуса вверху')
pickerJs = open(os.path.join(JS, 'FolderPicker.js'),
                encoding='utf-8').read()
bodyTpl = open(os.path.join(TPL, 'body.html'), encoding='utf-8').read()
uiJs5 = open(os.path.join(JS, 'Ui.js'), encoding='utf-8').read()
folderJs3 = open(os.path.join(JS, 'ModFolder.js'),
                 encoding='utf-8').read()
cardJs2 = open(os.path.join(JS, 'PhotoCard.js'), encoding='utf-8').read()
taskJs2 = open(os.path.join(JS, 'TaskWindow.js'), encoding='utf-8').read()
ck.check('9.2.1: выбор папки внизу списка не проматывает скролл наверх',
         'const oldTree = this.overlay.querySelector(\'.fp_tree\')' in
         pickerJs and
         'const scrollTop = oldTree ? oldTree.scrollTop : 0' in pickerJs and
         'tree.scrollTop = scrollTop' in pickerJs and
         'if (tree && !this.scrollToSelected)' in pickerJs)
ck.check('11.20: итог копирования/переноса пишется в строку статуса '
         'вверху, а не в alert',
         'id="topbar_status"' in bodyTpl and
         '.topbar .topbar_status {' in cssAuto and
         'static TOP_STATUS_MS = 20000' in uiJs5 and
         '    topStatus(text) {' in uiJs5 and
         'this.topStatusApply()' in uiJs5 and
         "sprintf('Скопировано объектов: %d'" in folderJs3 and
         "sprintf('Перенесено объектов: %d'" in folderJs3 and
         'this.ui.topStatus(msg)' in folderJs3 and
         'alert(msg)' not in folderJs3 and
         'this.ui.topStatus(\'Фотография добавлена в папку «\'' in
         cardJs2 and
         'alert(\'Фотография добавлена' not in cardJs2)
ck.check('12.13: вверху окна задачи видна скорость передачи данных',
         'function speedText(el, task) {' in taskJs2 and
         "formatSize(smooth) + '/с'" in taskJs2 and
         'const speed = speedText(el, task)' in taskJs2 and
         'overallText(el, task, percent)' in taskJs2 and
         'overallText(task, percent)' not in taskJs2)

# ===== 11.21: кнопки копирования мигают и пишут в окно =====

ck.section('11.21: отклик кнопок копирования')
ck.check('11.21: кнопки копирования мигают и показывают окно «скопировано»',
         'export function blinkButton(el)' in viewerJsKeys and
         "el.classList.add('viewer_copy_blink')" in viewerJsKeys and
         "copyLinkOrShow(url, 'Ссылка на фото:', el)" in viewerJsKeys and
         "copyLinkOrShow(url, 'Адрес файла:', el)" in viewerJsKeys and
         "copyLinkOrShow(url, 'Ссылка на видео:', this.link)" in videoJsKeys
         and
         "notify('Скопировано в буфер обмена')" in viewerJsKeys and
         '.viewer_copy_blink {' in cssAuto and
         '@keyframes viewer_copy_blink' in cssAuto and
         'z-index: 100700;' in cssAuto)

# ===== 11.22: кнопка полного экрана у фото и клавиша Enter входа =====

ck.section('11.22/24.13: полный экран фото и Enter в форме входа')
loginJsAuto = open(os.path.join(JS, 'ModLogin.js'), encoding='utf-8').read()
ck.check('11.22: круглая кнопка full screen внизу справа и выход по крестику',
         'START BLOCK: fullscreen_icon' in viewerTplAuto and
         'export function registerFullscreenButton(lightbox, pswp, provider)'
         in viewerJsKeys and
         "name: 'fullscreen-button'" in viewerJsKeys and
         "appendTo: 'root'" in viewerJsKeys and
         "el.classList.add('viewer_fs_btn')" in viewerJsKeys and
         'registerFullscreenButton(lightbox, pswp, provider)' in
         viewerJsKeys and
         'export function fullscreenSupported()' in viewerJsKeys and
         'export function syncFullscreenButton(pswp)' in viewerJsKeys and
         # the full screen goes away with the photo (the close cross)
         "pswp.on('close', () => {" in viewerJsKeys and
         'if (document.fullscreenElement)' in viewerJsKeys and
         'toggleViewerFullscreen(pswp, false)' in viewerJsKeys and
         "document.addEventListener('fullscreenchange', onFullscreen)" in
         viewerJsKeys and
         "el.classList.toggle('viewer_fs_on', on)" in viewerJsKeys and
         '.pswp .viewer_fs_btn {' in cssAuto and
         'right: 12px;' in cssAuto and
         'bottom: 12px;' in cssAuto and
         # 11.25: a square with the four corners (as on YouTube), not a
         # circle, the size of a top button
         'viewer_fs_box' in viewerTplAuto and
         'viewer_circle viewer_fs_circle' not in viewerTplAuto and
         '.viewer_fs_box {' in cssAuto and
         'width: 44px;' in cssAuto and
         'width: 52px;' in cssAuto and
         '.viewer_fs_box svg {' in cssAuto and
         '.viewer_fs_btn .viewer_fs_exit {' in cssAuto and
         '.viewer_fs_btn.viewer_fs_on .viewer_fs_enter {' in cssAuto and
         # a tap on the photo toggles the panel with the buttons in the
         # full screen too (the same PhotoSwipe class)
         "pswp.element.classList.toggle('pswp--ui-visible')" in
         viewerJsKeys and
         'export function toggleViewerBars(pswp)' in viewerJsKeys and
         'export function isViewerImage(originalEvent)' in viewerJsKeys and
         'toggleViewerBars(pswp)' in viewerJsKeys and
         'imageClickAction: function (point, originalEvent) {' in
         viewerJsKeys)
ck.check('24.13: Enter в полях логина и пароля работает как кнопка ОК',
         "document.addEventListener('keydown', (e) => this.onKeyDown(e))" in
         loginJsAuto and
         'onKeyDown(e) {' in loginJsAuto and
         "if (!e || e.key != 'Enter')" in loginJsAuto and
         'const login = $$(\'login_input\')' in loginJsAuto and
         'const password = $$(\'password_input\')' in loginJsAuto and
         'e.preventDefault()' in loginJsAuto and
         'this.onLoginBtn()' in loginJsAuto and
         'if (this.logging)' in loginJsAuto and
         'return await this.submitLogin()' in loginJsAuto and
         'async submitLogin()' in loginJsAuto)

# ===== 11.23/11.24: поворот в карточке и «Смотреть всё» =====

ck.section('11.23/11.24: поворот фото и просмотр всех подпапок')
cardTplAuto = open(os.path.join(TPL, 'w_photo_card.html'),
                   encoding='utf-8').read()
cardJsAuto = open(os.path.join(JS, 'PhotoCard.js'), encoding='utf-8').read()
baseJsAuto = open(os.path.join(JS, 'ModuleBase.js'), encoding='utf-8').read()
folderJsAuto = open(os.path.join(JS, 'ModFolder.js'), encoding='utf-8').read()
allTileTpl = open(os.path.join(TPL, 'w_folder_all_tile.html'),
                  encoding='utf-8').read()
allCardTpl = open(os.path.join(TPL, 'w_folder_all_card.html'),
                  encoding='utf-8').read()
treeJsAuto = open(os.path.join(JS, 'ModAlbumTree.js'),
                  encoding='utf-8').read()
albumTreeTpl = open(os.path.join(TPL, 'mod_album_tree.html'),
                    encoding='utf-8').read()
folderTpl = open(os.path.join(TPL, 'mod_folder.html'),
                 encoding='utf-8').read()
allPageTpl = open(os.path.join(TPL, 'mod_all.html'), encoding='utf-8').read()
allGroupTpl = open(os.path.join(TPL, 'w_all_group.html'),
                   encoding='utf-8').read()
shareAllTpl = open(os.path.join(TPL, 'share_all.html'),
                   encoding='utf-8').read()
allCardShareTpl = open(os.path.join(TPL, 'w_folder_all_card_share.html'),
                       encoding='utf-8').read()
allJs = open(os.path.join(JS, 'ModAll.js'), encoding='utf-8').read()
uiJsAll = open(os.path.join(JS, 'Ui.js'), encoding='utf-8').read()
thumbJs = open(os.path.join(JS, 'ThumbQueue.js'), encoding='utf-8').read()
ck.check('11.23: в карточке фото две кнопки поворота, поворот сохраняется',
         'photo_card_rotate' in cardTplAuto and
         "ui.photoCard.onRotate('ccw')" in cardTplAuto and
         "ui.photoCard.onRotate('cw')" in cardTplAuto and
         'id="photo_card_rotate_cw"' in cardTplAuto and
         'id="photo_card_rotate_ccw"' in cardTplAuto and
         'async onRotate(direction)' in cardJsAuto and
         "'/api/photo/rotate'" in cardJsAuto and
         "img.src = resp['preview']" in cardJsAuto and
         'this.rotating' in cardJsAuto and
         '.photo_card_rotate {' in cssAuto and
         'onRotated' in cardJsAuto and
         'async open(photo, onSaved=null, context=null, onRotated=null)' in
         cardJsAuto)
ck.check('11.23: поворот пересобирает слайд просмотрщика с новыми '
         'размерами (без искажения пропорций)',
         'export function patchRotatedData(data, resp)' in viewerJsKeys and
         'patchRotatedData(data, resp)' in viewerJsKeys and
         'const source = pswp.options ? pswp.options.dataSource : null' in
         viewerJsKeys and
         'patchRotatedData(source[index], resp)' in viewerJsKeys and
         'pswp.refreshSlideContent(index)' in viewerJsKeys and
         'pswp.updateSize(true)' in viewerJsKeys and
         'rebuilt.push(index)' in viewerJsKeys)
ck.check('11.23: повёрнутое фото обновляет плитки страницы и просмотрщик',
         'export function applyViewerRotated(pswp, oldHash, resp)' in
         viewerJsKeys and
         'applyViewerRotated(this.lightbox.pswp, oldHash, resp)' in baseJsAuto
         and
         'onSlideCardRotated(oldHash, resp)' in baseJsAuto and
         'applyPhotoRotated(oldHash, resp)' in baseJsAuto and
         'async onPhotoCardRotated(oldHash, resp)' in folderJsAuto and
         "img.src = resp['thumb']" in baseJsAuto and
         '(oldHash, resp) => this.onSlideCardRotated(oldHash, resp)' in
         baseJsAuto and
         '(oldHash, resp) => this.onPhotoCardRotated(oldHash, resp)' in
         folderJsAuto)
ck.check('11.25: плитка «Смотреть всё» — ссылка на страницу #all?path=',
         os.path.isfile(os.path.join(TPL, 'w_folder_all_tile.html')) and
         'START BLOCK: cover_img' in allTileTpl and
         'Смотреть всё' in allTileTpl and
         "window.location.hash='{all_link}'" in allTileTpl and
         'allTileHtml(folder)' in baseJsAuto and
         'allTileHtml(folder)' in folderJsAuto and
         "if ((folder['allMediaCount'] || 0) > 0)" in folderJsAuto and
         "case 'viewAll':" not in folderJsAuto and
         'allPageLink()' in baseJsAuto and
         "return mklink('all', {'path': this.path || ''})" in baseJsAuto and
         'async onViewAll(startHash=null)' in baseJsAuto and
         "'/api/folder/all-photos'" in baseJsAuto and
         'slideDataFromRow(row)' in baseJsAuto and
         '.folder_all_tile {' in cssAuto and
         '.folder_all_label {' in cssAuto)
ck.check('11.24: «Смотреть всё» обособлена — своя строка над остальными, '
         'отступ и линия под ней',
         'START BLOCK: folder_all_section' in albumTreeTpl and
         'folder_all_box folder_all_box_cards' in albumTreeTpl and
         'START BLOCK: folder_all_section' in folderTpl and
         'folder_all_box folder_all_box_tiles' in folderTpl and
         "tpl.assign('folder_all_section'," in treeJsAuto and
         "tpl.assign('folder_all_section'," in folderJsAuto and
         albumTreeTpl.index('folder_all_section') <
         albumTreeTpl.index('id="folder_list"') and
         folderTpl.index('folder_all_section') <
         folderTpl.index('class="folder_tiles"') and
         '.folder_all_box {' in cssAuto and
         'border-bottom: 1px solid rgba(90,170,235,0.3);' in cssAuto and
         'margin-bottom: 16px;' in cssAuto and
         '.folder_all_box_tiles {' in cssAuto and
         '.folder_all_box_cards {' in cssAuto)
ck.check('11.25: карточка «Смотреть всё» есть и на странице «Альбомы»',
         os.path.isfile(os.path.join(TPL, 'w_folder_all_card.html')) and
         'START BLOCK: cover_img' in allCardTpl and
         'Смотреть всё' in allCardTpl and
         "window.location.hash='{all_link}'" in allCardTpl and
         'album_card_all' in allCardTpl and
         'allCardHtml(folder)' in baseJsAuto and
         "this.ui.tplOpen('w_folder_all_card.html')" in baseJsAuto and
         'allCardHtml(folder)' in treeJsAuto and
         "if ((folder['allMediaCount'] || 0) > 0)" in treeJsAuto and
         "case 'viewAll':" not in treeJsAuto and
         '.album_card_all {' in cssAuto)
ck.check('11.24: режим «Смотреть всё» открывает просмотрщик без DOM-плиток',
         'export async function lightboxOpen(gallery, onRegister=null, ' \
         'items=null)' in viewerJsKeys and
         'options.dataSource = items' in viewerJsKeys and
         'lightboxOpen(null, (lightbox, pswp) =>' in baseJsAuto and
         'registerViewerUi(lightbox, pswp, this.ui, options), items)' in
         baseJsAuto and
         "options['viewAll'] = true" in baseJsAuto and
         "'folderPath': row['folderPath'] || ''" in baseJsAuto and
         "'photoLink': (hash, path) =>" in baseJsAuto)
ck.check('11.25: кнопка Random есть в любом просмотрщике фото и зелёная, '
         'когда включена',
         'START BLOCK: random_icon' in viewerTplAuto and
         'export function registerRandomButton(lightbox, pswp, provider, ' \
         'options)' in viewerJsKeys and
         'if (options && options.noRandom)' in viewerJsKeys and
         'if (!options || !options.viewAll)' not in viewerJsKeys and
         'registerRandomButton(lightbox, pswp, provider, options)' in
         viewerJsKeys and
         "el.classList.add('viewer_random_btn')" in viewerJsKeys and
         "el.classList.toggle('viewer_random_on', on)" in viewerJsKeys and
         'export function randomIndex(pswp, from, num)' in viewerJsKeys and
         'export function installRandomNavigation(pswp)' in viewerJsKeys and
         'scroll.moveIndexBy = function (diff, animate, velocityX)' in
         viewerJsKeys and
         'pswp.randomHistory.push(from)' in viewerJsKeys and
         'pswp.randomHistory.pop()' in viewerJsKeys and
         'pswp.randomHistory = pswp.randomOn ?' in viewerJsKeys and
         '.viewer_random_on .viewer_random_circle {' in cssAuto and
         'background-color: #35b46c;' in cssAuto)
ck.check('11.24: Random — круглая пиктограмма, подпись всплывает снизу при '
         'наведении',
         'viewer_circle viewer_random_circle' in viewerTplAuto and
         '<svg' in viewerTplAuto.split('START BLOCK: random_icon')[1] and
         'viewer_random_tip' in viewerTplAuto and
         'Случайный порядок фотографий' in viewerTplAuto and
         'Random' not in viewerTplAuto.split('START BLOCK: random_icon')[1]
         .split('END BLOCK: random_icon')[0] and
         "el.style.overflow = 'visible'" in viewerJsKeys and
         'el.title' not in viewerJsKeys.split(
             'export function syncRandomButton')[1].split('export function')[0]
         and
         'el.setAttribute(\'aria-label\', \'Случайный порядок '
         'фотографий\')' in viewerJsKeys and
         '.viewer_random_circle {' in cssAuto and
         '.viewer_random_tip {' in cssAuto and
         'top: 38px;' in cssAuto and
         '.viewer_random_btn:hover .viewer_random_tip,' in cssAuto and
         '.viewer_random_btn:focus .viewer_random_tip {' in cssAuto)

ck.check('11.25: страница «Смотреть всё» — папки подряд, путь с крошками, '
         'фото и видео, «Показать ещё»',
         os.path.isfile(os.path.join(TPL, 'mod_all.html')) and
         os.path.isfile(os.path.join(TPL, 'w_all_group.html')) and
         os.path.isfile(os.path.join(JS, 'ModAll.js')) and
         'START BLOCK: group_row' in allPageTpl and
         'START BLOCK: more_btn' in allPageTpl and
         'START BLOCK: photos' in allGroupTpl and
         'START BLOCK: videos' in allGroupTpl and
         '{breadcrumbs_html}' in allGroupTpl and
         'new ModAll(this)' in uiJsAll and
         "super(ui, 'all', 'Смотреть всё')" in allJs and
         "'/api/folder/all-media'" in allJs and
         "'/api/folder/all-videos'" in allJs and
         'all_group_path' in allGroupTpl and
         'groupMeta(group)' in allJs and
         'rowCount(groups)' in allJs and
         'loadMore()' in allJs and
         "case 'allMore':" in allJs and
         '.all_groups {' in cssAuto and
         '.all_group_head {' in cssAuto and
         '.all_group_path.breadcrumbs {' in cssAuto)
ck.check('11.25: в просмотрщике «Смотреть всё» есть корзина (фото из '
         'его папки), список слайдов кэшируется и просится параллельно',
         "'photoCanDelete': !!row['canDelete']" in baseJsAuto and
         "'photoHash': row['hash'] || ''" in baseJsAuto and
         "delete options['onDelete']" not in baseJsAuto and
         'async deleteSlidePhoto(data)' in allJs and
         "'/api/folder/photo/delete'" in allJs and
         "'path': folderPath, 'linkName': linkName" in allJs and
         'this.pendingOpenHash = nextHash || null' in allJs and
         'this.pendingOpenHash = null' in allJs and
         'args[\'photo\'] || this.pendingOpenHash' in allJs and
         'async viewAllRows()' in baseJsAuto and
         'async allPhotos(quiet=false)' in allJs and
         'async fetchAllPhotos(quiet=false)' in allJs and
         'this.photosCache = rows' in allJs and
         'Promise.all(rest)' in allJs and
         'busyStart(this.ui, 250)' in allJs and
         'this.allPhotos(true).catch' in allJs and
         'async viewAllRows() {' in allJs)
ck.check('11.25: порция, разрезавшая папку, дописывает плитки, а не '
         'пересобирает группу (плитки не теряют картинки), и очередь '
         'миниатюр не встаёт из-за пропавшей картинки',
         'appendToGroup(el, group)' in allJs and
         'this.appendToGroup(box.lastElementChild, group)' in allJs and
         'box.removeChild' not in allJs and
         'el.parentNode.removeChild' not in allJs and
         'appendToGroup(el, group)' in shareJs and
         'this.appendToGroup(box.lastElementChild, group)' in shareJs and
         'static TIMEOUT = 20000' in thumbJs and
         'setTimeout(done, ThumbQueue.TIMEOUT)' in thumbJs and
         'img.isConnected === false' in thumbJs and
         'let finished = false' in thumbJs)
ck.check('11.25: «Смотреть всё» у публичной ссылки — тоже страница с '
         'группами (и своя карточка-ссылка)',
         os.path.isfile(os.path.join(TPL, 'share_all.html')) and
         os.path.isfile(os.path.join(TPL, 'w_folder_all_card_share.html')) and
         'START BLOCK: group_row' in shareAllTpl and
         'data-all="1"' in allCardShareTpl and
         "all = params.get('all') == '1'" in shareJs and
         'async loadAll()' in shareJs and
         'renderAll()' in shareJs and
         'groupPathHtml(group)' in shareJs and
         'async openPhotos(startHash)' in shareJs and
         'slideDataFromRow(row)' in shareJs and
         "'/all-photos'" in shareJs and
         "'/all-videos'" in shareJs and
         'async loadMoreAll()' in shareJs and
         'allCardHtml(folder)' in shareJs and
         'shareUrl(token, rel, all=false)' in shareJs and
         'allCardHtml' in shareJs and
         'mediaHashOfUrl' in shareJs and
         '/\\/api\\/(?:media|share\\/[0-9a-f]+\\/photo)\\/'
         '([0-9a-f]{64})/' in viewerJsKeys)
ck.finish('client checks')
