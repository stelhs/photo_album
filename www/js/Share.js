import { StrontiumTpl } from './StrontiumTpl.js'
import { lightboxOpen, mediaHashOfUrl, registerViewerUi }
    from './PhotoViewer.js'
import { bindVideoTiles, openVideoViewer, videoItemsFromRows,
         videoTileHtml }
    from './PhotoViewer_Video.js'
import { ArchiveBox } from './Archives_UI.js'
import { tagsHtml } from './Tags.js'
import { assignTileCaption, cameraLabel } from './Caption.js'
import { ThumbQueue } from './ThumbQueue.js'
import { busyEnd, busyStart } from './Busy.js'

// 21.3: the rows of a long shared folder come in portions of PAGE rows
const PAGE = 100



// Public folder page (share link /s/TOKEN/relpath, see shareUrl).
// Works without login; navigation stays inside the shared folder (12.2).
// Page markup lives in share_page.html, w_folder_card_share.html,
// w_photo_tile.html and w_breadcrumbs_share.html (from /api/setup).
function parseLocation() {
    const parts = window.location.pathname.split('/').filter(x => x)
    let token = ''
    if (parts.length > 0 && parts[0] == 's')
        token = parts[1] || ''
    else
        token = parts[0] || ''
    let rel = ''
    if (parts.length > 2) {
        const decoded = parts.slice(2).map((item) => {
            try {
                return decodeURIComponent(item)
            } catch (err) {
                return item
            }
        })
        rel = decoded.join('/')
    }
    // 11.25: ?all=1 is the page "Смотреть всё" of the share link
    let all = false
    try {
        const params = new URLSearchParams(window.location.search)
        all = params.get('all') == '1'
    } catch (err) {}
    return {'token': token, 'rel': rel, 'all': all}
}


function shareUrl(token, rel, all=false) {
    let url = '/s/' + encodeURIComponent(token)
    if (rel) {
        const enc = rel.split('/').map(x => encodeURIComponent(x)).join('/')
        url += '/' + enc
    }
    if (all)
        url += '?all=1'
    return url
}


function shareGo(el, event) {
    if (event)
        event.preventDefault()
    if (window.sharePage)
        window.sharePage.go(el.dataset.rel || '', !!el.dataset.all)
    return false
}


window.shareGo = shareGo


/**
 * The public page of a share link (/s/TOKEN/...): the album content
 *  without a login, the navigation inside the shared tree, the
 *  archives made by the link.
 */
class SharePage {
    constructor() {
        // 11.10: the public page has no folders panel (no session, no
        // folders of a photo for an anonymous visitor)
        this.sharePage = true
        this.div = document.getElementById('shareContent')
        const loc = parseLocation()
        this.token = loc.token
        this.rel = loc.rel
        // 11.25: the page "Смотреть всё" of the share link
        this.allMode = loc.all
        this.templates = null
        this.folder = null
        this.lightbox = null
        this.videoBinder = null
        this.archiveBox = null
        // 11.25: the groups of the page "Смотреть всё"
        this.groups = []
        this.allTotal = 0
        this.allLoaded = 0
        this.allCounts = {'photos': 0, 'videos': 0}
        this.videoItems = null
        // 17.21: the public page does NOT watch the maintenance state:
        // the share links are served while the storage is actualized or
        // synchronized, so there is nothing to wait out
        window.addEventListener('popstate', () => {
            const cur = parseLocation()
            this.token = cur.token
            this.rel = cur.rel
            this.allMode = cur.all
            this.load()
        })
    }

    async init() {
        await this.load()
    }

    // Page templates come from the server (GET /api/setup, no auth)
    async obtainTemplates() {
        if (this.templates)
            return
        const resp = await fetch('/api/setup')
        const data = await resp.json()
        this.templates = data['templates'] || {}
    }

    tplOpen(fName, marks={}) {
        if (!this.templates || !(fName in this.templates))
            throw new Error(sprintf('Template %s is not defined', fName))
        return new StrontiumTpl(this.templates[fName], marks)
    }

    // 24.10: a slow answer shows the spinner here too
    async checkJson(url, opts={}) {
        busyStart(this, 250)
        try {
            return await this.checkJsonRaw(url, opts)
        } finally {
            busyEnd()
        }
    }

    async checkJsonRaw(url, opts={}) {
        const resp = await fetch(url, opts)
        let data = null
        try {
            data = await resp.json()
        } catch (err) {
            throw new Error('ошибка ответа сервера')
        }
        if (data['status'] != 'ok')
            throw new Error(data['reason'] || 'ошибка запроса')
        return data
    }

    async getJson(url) {
        return await this.checkJson(url, {credentials: 'same-origin'})
    }

    async postJson(url, params={}) {
        return await this.checkJson(url, {
            'method': 'POST', 'credentials': 'same-origin',
            'headers': {'Content-Type': 'application/json',
                        'X-Requested-With': 'XMLHttpRequest'},
            'body': JSON.stringify(params)})
    }

    // 20.5: the archive by link (limited by shareArchiveMaxSize)
    downloadArchive(kind) {
        const subEl = document.getElementById('download_subfolders')
        const subfolders = subEl ? !!subEl.checked : true
        const boxEl = document.getElementById('archive_status')
        if (!this.archiveBox)
            this.archiveBox = new ArchiveBox(boxEl, {
                'provider': this, 'mode': 'share',
                'shareToken': this.token,
                'onFinish': () => this.onArchiveFinished()})
        return this.archiveBox.start(kind, this.rel || '', subfolders)
    }

    // The share archive is ready, cancelled or deleted - reload
    // the page (progress block buttons live until a re-render)
    async onArchiveFinished() {
        await this.load()
    }

    tplRender(fName, block=null, data={}) {
        const tpl = this.tplOpen(fName)
        tpl.assign(null)
        if (block)
            tpl.assign(block, data)
        else
            tpl.assign(null, data)
        return tpl.result()
    }

    stopLightbox() {
        // 21.5: a viewer that is still loading (async) is dropped too
        this._lightboxToken = (this._lightboxToken || 0) + 1
        if (this.lightbox) {
            try { this.lightbox.destroy() } catch (err) {}
            this.lightbox = null
        }
        if (this.videoBinder) {
            try { this.videoBinder.destroy() } catch (err) {}
            this.videoBinder = null
        }
        // 11.25: the videos of the whole subtree are asked for again when
        // the page changes
        this.videoItems = null
    }

    errorShow(msg) {
        this.stopLightbox()
        if (this.templates) {
            this.div.innerHTML = this.tplRender('share_page.html', 'error',
                                                {'message': escapeHtml(msg)})
        } else {
            this.div.textContent = msg
        }
    }

    async load() {
        this.stopLightbox()
        try {
            await this.obtainTemplates()
        } catch (err) {
            this.errorShow('Ошибка загрузки шаблонов: ' + err)
            return
        }
        if (this.allMode) {
            await this.loadAll()
            return
        }
        this.stopMore()
        try {
            // 21.3: the first portion of the rows (100); the rest comes
            // while scrolling
            const params = new URLSearchParams({'offset': 0, 'limit': PAGE})
            if (this.rel)
                params.set('path', this.rel)
            const url = '/api/share/' + encodeURIComponent(this.token) +
                '?' + params.toString()
            const resp = await fetch(url)
            const data = await resp.json()
            if (data['status'] != 'ok') {
                if (data['errCode'] == 'maintenance') {
                    // 17.21: the share routes are open while the storage
                    // is actualized, this answer is only a fallback
                    this.errorShow('Сайт временно недоступен. ' +
                                   'Подождите, пожалуйста, сайт будет ' +
                                   'доступен чуть позже.')
                    return
                }
                this.errorShow(data['reason'] || 'Папка не найдена')
                return
            }
            this.folder = data['folder']
            document.title = this.folder.name + ' - Фотоальбом'
            this.render()
        } catch (err) {
            this.errorShow('Ошибка загрузки: ' + err)
        }
    }

    // 21.3: the next portion of the rows of the shared folder (11.25: of
    // the groups of the page "Смотреть всё" in the all mode)
    async loadMore() {
        if (this.loadingMore || !this.folder)
            return
        if (this.allMode) {
            await this.loadMoreAll()
            return
        }
        const more = this.photoOffset < this.photosTotal ||
                     this.videoOffset < this.videosTotal
        if (!more)
            return
        this.loadingMore = true
        const offset = Math.min(this.photoOffset, this.videoOffset)
        try {
            const params = new URLSearchParams({'offset': offset,
                                                'limit': PAGE})
            if (this.rel)
                params.set('path', this.rel)
            const resp = await fetch('/api/share/' +
                                     encodeURIComponent(this.token) + '?' +
                                     params.toString())
            const data = await resp.json()
            if (data['status'] != 'ok')
                return
            const folder = data['folder'] || {}
            const photos = folder.photos || []
            const videos = folder.videos || []
            const photoHtml = []
            for (let i = 0; i < photos.length; i++) {
                if (offset + i < this.photoOffset)
                    continue
                photoHtml.push(this.photoTileHtml(photos[i]))
            }
            const videoHtml = []
            for (let i = 0; i < videos.length; i++) {
                if (offset + i < this.videoOffset)
                    continue
                videoHtml.push(videoTileHtml(this, videos[i]))
            }
            const photoGrid = document.getElementById('photo_grid')
            if (photoGrid && photoHtml.length) {
                photoGrid.insertAdjacentHTML('beforeend',
                                             photoHtml.join(''))
                ThumbQueue.attach(photoGrid)
            }
            const videoGrid = document.getElementById('video_grid')
            if (videoGrid && videoHtml.length) {
                videoGrid.insertAdjacentHTML('beforeend',
                                             videoHtml.join(''))
                ThumbQueue.attach(videoGrid)
            }
            this.photoOffset = Math.max(
                this.photoOffset,
                Math.min(this.photosTotal, offset + photos.length))
            this.videoOffset = Math.max(
                this.videoOffset,
                Math.min(this.videosTotal, offset + videos.length))
        } catch (err) {
        } finally {
            this.loadingMore = false
            this.updateMore()
        }
    }

    updateMore() {
        const more = this.allMode ?
            (this.allLoaded < this.allTotal) :
            (this.photoOffset < this.photosTotal ||
             this.videoOffset < this.videosTotal)
        const btn = document.getElementById('photos_more')
        if (btn && btn.parentNode)
            btn.parentNode.style.display = more ? '' : 'none'
        if (!more)
            this.stopMore()
    }

    // 21.3: the next portion is loaded while scrolling
    watchMore() {
        this.stopMore()
        const btn = document.getElementById('photos_more')
        if (!btn || !('IntersectionObserver' in window))
            return
        this.moreObserver = new IntersectionObserver((entries) => {
            for (let entry of entries) {
                if (entry.isIntersecting)
                    this.loadMore()
            }
        }, {'rootMargin': '600px 0px'})
        this.moreObserver.observe(btn)
    }

    stopMore() {
        if (this.moreObserver) {
            this.moreObserver.disconnect()
            this.moreObserver = null
        }
    }

    go(rel, all=false) {
        const url = shareUrl(this.token, rel, all)
        try {
            history.pushState(null, '', url)
        } catch (err) {}
        this.rel = rel || ''
        this.allMode = !!all
        this.load()
    }

    childRel(row) {
        const part = row['dirName'] || row['path'].split('/').pop()
        return this.rel ? this.rel + '/' + part : part
    }

    breadcrumbsHtml() {
        // empty crumbs and "/" are not shown (the share root)
        const crumbs = (this.folder.breadcrumbs || []).filter((crumb) => {
            const name = String((crumb && crumb.name) || '').trim()
            return name != '' && name != '/'
        })
        let html = ''
        for (let i = 0; i < crumbs.length; i++) {
            const crumb = crumbs[i]
            const isLast = (i == crumbs.length - 1)
            if (i > 0)
                html += this.tplRender('w_breadcrumbs_share.html',
                                       'crumb_sep')
            const title = escapeHtml(crumb.name)
            if (isLast) {
                html += this.tplRender('w_breadcrumbs_share.html',
                                       'crumb_current', {'title': title})
            } else {
                const link = shareUrl(this.token, crumb.path)
                html += this.tplRender('w_breadcrumbs_share.html',
                                       'crumb_link', {
                                           'link': escapeHtml(link),
                                           'rel': escapeHtml(crumb.path),
                                           'title': title})
            }
        }
        return html
    }

    folderCardHtml(row) {
        const tpl = this.tplOpen('w_folder_card_share.html')
        let meta = sprintf('%d фото', row.photoCount)
        if (row.videoCount)
            meta += sprintf(' \u00b7 %d видео', row.videoCount)
        if (row.childCount) {
            meta += sprintf(' \u00b7 %d %s', row.childCount,
                            pluralRu(row.childCount, 'подпапка',
                                     'подпапки', 'подпапок'))
        }
        tpl.assign(null, {
            'rel': escapeHtml(this.childRel(row)),
            'title': escapeHtml(row.name),
            'meta': escapeHtml(meta)})
        if (row.cover)
            tpl.assign('cover_img', {'cover': escapeHtml(row.cover)})
        else
            tpl.assign('no_cover')
        if (row.description) {
            tpl.assign('description',
                       {'description': escapeHtml(row.description)})
        }
        const tags = row.tags || []
        if (tags.length) {
            tpl.assign('tags')
            for (let tag of tags)
                tpl.assign('tag', {'title': escapeHtml(tag)})
        }
        return tpl.result()
    }

    // 11.25: the card "Смотреть всё" of the share page: the same card as
    // on the "Albums" page, a click opens the page of all media of the
    // shared subtree
    allCardHtml(folder) {
        const tpl = this.tplOpen('w_folder_all_card_share.html')
        tpl.assign(null, {
            'cover': escapeHtml(folder.allCover || ''),
            'rel': escapeHtml(this.rel || ''),
            'meta': escapeHtml(this.allMediaText(folder))})
        if (folder.allCover)
            tpl.assign('cover_img',
                       {'cover': escapeHtml(folder.allCover)})
        return tpl.result()
    }

    // 11.25: how many photos and videos the subfolders of the share keep
    allMediaText(folder) {
        const photos = folder.allPhotosCount || 0
        const videos = folder.allVideosCount || 0
        let text = sprintf('%d фото', photos)
        if (videos)
            text += sprintf(' \u00b7 %d видео', videos)
        return text + ' в подпапках'
    }

    // 11.25: the page "Смотреть всё" of the share link: the groups of the
    // shared subtree (the same groups as on the site, with the public
    // addresses of the media and the paths inside the share)
    async loadAll() {
        this.stopMore()
        this.stopLightbox()
        this.groups = []
        this.allTotal = 0
        this.allLoaded = 0
        this.videoItems = null
        try {
            const params = new URLSearchParams({'offset': 0, 'limit': PAGE})
            if (this.rel)
                params.set('path', this.rel)
            const url = '/api/share/' + encodeURIComponent(this.token) +
                '/all?' + params.toString()
            const resp = await fetch(url)
            const data = await resp.json()
            if (data['status'] != 'ok') {
                this.errorShow(data['reason'] || 'Папка не найдена')
                return
            }
            this.folder = data['folder'] || {}
            this.groups = data['groups'] || []
            this.allTotal = data['total'] || 0
            this.allLoaded = this.rowCount(this.groups)
            this.allCounts = {'photos': data['photosTotal'] || 0,
                              'videos': data['videosTotal'] || 0}
            document.title = 'Смотреть всё - ' +
                (this.folder.name || '') + ' - Фотоальбом'
            this.renderAll()
        } catch (err) {
            this.errorShow('Ошибка загрузки: ' + err)
        }
    }

    // 11.25: how many rows (photos and videos) the groups hold
    rowCount(groups) {
        let count = 0
        for (let group of (groups || []))
            count += (group['photos'] || []).length +
                (group['videos'] || []).length
        return count
    }

    allMetaText() {
        let text = sprintf('%d фото', this.allCounts.photos)
        if (this.allCounts.videos)
            text += sprintf(' \u00b7 %d видео', this.allCounts.videos)
        if (this.allTotal)
            text += ' в папках и подпапках'
        return text
    }

    groupMeta(group) {
        let meta = sprintf('%d фото', group['photosTotal'] || 0)
        if (group['videosTotal'])
            meta += sprintf(' \u00b7 %d видео', group['videosTotal'])
        return meta
    }

    // 11.25: the path of a folder of the shared subtree: every level is
    // a link inside the share link
    groupPathHtml(group) {
        const crumbs = (group['breadcrumbs'] || []).filter((crumb) => {
            const name = String((crumb && crumb.name) || '').trim()
            return name != '' && name != '/'
        })
        let html = ''
        for (let i = 0; i < crumbs.length; i++) {
            const crumb = crumbs[i]
            if (i > 0)
                html += this.tplRender('w_breadcrumbs_share.html',
                                       'crumb_sep')
            const title = escapeHtml(crumb.name)
            const link = shareUrl(this.token, crumb.path || '')
            html += this.tplRender('w_breadcrumbs_share.html', 'crumb_link', {
                'link': escapeHtml(link),
                'rel': escapeHtml(crumb.path || ''),
                'title': title})
        }
        return html
    }

    // 11.25: one folder of the page: its path, its photos, its videos
    groupHtml(group) {
        const tpl = this.tplOpen('w_all_group.html')
        tpl.assign(null, {
            'breadcrumbs_html': this.groupPathHtml(group),
            'meta': escapeHtml(this.groupMeta(group))})
        const photos = group['photos'] || []
        const videos = group['videos'] || []
        if (photos.length) {
            tpl.assign('photos')
            for (let row of photos)
                tpl.assign('photo_row', {'html': this.photoTileHtml(row)})
        }
        if (videos.length) {
            tpl.assign('videos')
            for (let row of videos)
                tpl.assign('video_row',
                           {'html': videoTileHtml(this, row)})
        }
        return tpl.result()
    }

    renderAll() {
        ThumbQueue.cancel()
        this.stopLightbox()
        const tpl = this.tplOpen('share_all.html')
        tpl.assign(null)
        tpl.assign(null, {
            'breadcrumbs_html': this.breadcrumbsHtml(),
            'meta': escapeHtml(this.allMetaText())})
        if (this.groups.length) {
            tpl.assign('groups')
            for (let group of this.groups)
                tpl.assign('group_row', {'html': this.groupHtml(group)})
        } else {
            tpl.assign('empty')
        }
        if (this.allLoaded < this.allTotal)
            tpl.assign('more_btn')
        this.div.innerHTML = tpl.result()
        ThumbQueue.attach(this.div)
        this.bindGroups()
        this.watchMore()
    }

    // 11.25: the clicks of the page "Смотреть всё": a photo opens the
    // viewer of all photos of the shared subtree, a video - the video
    // viewer of it
    bindGroups() {
        for (let box of this.div.querySelectorAll('#all_groups .all_group')) {
            if (box.dataset.bound)
                continue
            box.dataset.bound = '1'
            box.addEventListener('click', (e) => this.onGroupClick(e))
        }
    }

    onGroupClick(e) {
        const target = e.target
        if (!target || !target.closest)
            return
        const videoTile = target.closest('.video_tile')
        if (videoTile) {
            e.preventDefault()
            this.openVideo(videoTile.dataset.hash || '')
            return
        }
        const tile = target.closest('.photo_tile')
        if (!tile)
            return
        e.preventDefault()
        const link = tile.querySelector('a.photo_link')
        const hash = mediaHashOfUrl(link ? link.getAttribute('href') : '')
        this.openPhotos(hash)
    }

    shareApiUrl(path, params) {
        let url = '/api/share/' + encodeURIComponent(this.token) + path
        const query = new URLSearchParams(params || {})
        if (this.rel)
            query.set('path', this.rel)
        const text = query.toString()
        return text ? (url + '?' + text) : url
    }

    // 11.25: the photo viewer of the whole shared subtree (the slides
    // come from /api/share/<token>/all-photos, not from the tiles)
    async openPhotos(startHash) {
        this.stopLightbox()
        const token = (this._lightboxToken = (this._lightboxToken || 0) + 1)
        const rows = []
        let offset = 0
        try {
            while (true) {
                const resp = await fetch(this.shareApiUrl('/all-photos', {
                    'offset': offset, 'limit': 500}))
                const data = await resp.json()
                if (data['status'] != 'ok')
                    throw new Error(data['reason'] || 'ошибка запроса')
                const page = data['photos'] || []
                for (let row of page)
                    rows.push(row)
                offset += page.length
                if (!page.length || offset >= (data['total'] || 0) ||
                        offset >= 10000)
                    break
            }
        } catch (err) {
            this.errorShow('Ошибка загрузки: ' + (err.message || err))
            return
        }
        if (token !== this._lightboxToken || !rows.length)
            return
        let start = 0
        if (startHash) {
            for (let i = 0; i < rows.length; i++) {
                if ((rows[i]['hash'] || '') == startHash) {
                    start = i
                    break
                }
            }
        }
        const items = rows.map(row => this.slideDataFromRow(row))
        const lightbox = await lightboxOpen(null, (lightbox, pswp) =>
            registerViewerUi(lightbox, pswp, this), items)
        if (token !== this._lightboxToken || !lightbox) {
            try { if (lightbox) lightbox.destroy() } catch (err) {}
            return
        }
        this.lightbox = lightbox
        lightbox.loadAndOpen(start)
    }

    // 11.25: a row of /api/share/<token>/all-photos as a slide of the
    // viewer: the same fields the tile of the page gives the viewer
    slideDataFromRow(row) {
        const tagsText = (row['tags'] || []).map(t => '#' + t).join(' ')
        return {
            'src': row['preview'] || row['url'] || '',
            'width': row['width'] ? row['width'] : 0,
            'height': row['height'] ? row['height'] : 0,
            'msrc': row['thumb'] || '',
            'caption': row['description'] || '',
            'pswpTags': tagsText,
            'photoName': row['name'] || '',
            'photoOrig': row['origName'] || '',
            'pswpMeta': row['hasMeta'] ? '1' : '',
            'pswpDate': row['dateTaken'] || '',
            'pswpCamera': cameraLabel(row['cameraMake'],
                                      row['cameraModel']),
            'photoOriginal': row['url'] || '',
            'photoBytes': row['size'] ? row['size'] : 0,
            'photoCanEdit': false,
            'photoCanDelete': false,
            'blobUrl': row['blobUrl'] || '',
            'folderPath': ''}
    }

    // 11.25: the video viewer of the whole shared subtree
    async openVideo(hash) {
        if (!this.videoItems) {
            const rows = []
            let offset = 0
            try {
                while (true) {
                    const resp = await fetch(this.shareApiUrl('/all-videos', {
                        'offset': offset, 'limit': 500}))
                    const data = await resp.json()
                    if (data['status'] != 'ok')
                        throw new Error(data['reason'] || 'ошибка запроса')
                    const page = data['videos'] || []
                    for (let row of page)
                        rows.push(row)
                    offset += page.length
                    if (!page.length || offset >= (data['total'] || 0) ||
                            offset >= 10000)
                        break
                }
            } catch (err) {
                this.errorShow('Ошибка загрузки: ' + (err.message || err))
                return
            }
            this.videoItems = videoItemsFromRows(rows, '')
        }
        if (!this.videoItems.length)
            return
        let index = 0
        for (let i = 0; i < this.videoItems.length; i++) {
            if ((this.videoItems[i]['hash'] || '') == hash) {
                index = i
                break
            }
        }
        openVideoViewer(this.videoItems, index, this, {})
    }

    // 11.25: the next portion of the groups of the page "Смотреть всё":
    // a folder the portion cut in the middle joins its last group
    async loadMoreAll() {
        if (this.loadingMore || this.allLoaded >= this.allTotal)
            return
        const box = document.getElementById('all_groups')
        if (!box)
            return
        this.loadingMore = true
        try {
            const resp = await fetch(this.shareApiUrl('/all', {
                'offset': this.allLoaded, 'limit': PAGE}))
            const data = await resp.json()
            if (data['status'] != 'ok')
                return
            this.allTotal = data['total'] || this.allTotal
            const groups = data['groups'] || []
            let added = 0
            for (let group of groups) {
                added += this.rowCount([group])
                const last = this.groups[this.groups.length - 1]
                const same = last &&
                    (last['path'] || '') == (group['path'] || '')
                if (same) {
                    last['photos'] = (last['photos'] || []).concat(
                        group['photos'] || [])
                    last['videos'] = (last['videos'] || []).concat(
                        group['videos'] || [])
                    // 11.25: only the new tiles are added to the group: the
                    // tiles that are already on the page stay
                    this.appendToGroup(box.lastElementChild, group)
                } else {
                    this.groups.push(group)
                    box.insertAdjacentHTML('beforeend',
                                           this.groupHtml(group))
                    ThumbQueue.attach(box.lastElementChild)
                }
            }
            this.allLoaded += added
            this.bindGroups()
        } catch (err) {
        } finally {
            this.loadingMore = false
            this.updateMore()
        }
    }

    // 11.25: the rows of a folder that a portion cut in the middle go to
    // the grids of its group
    appendToGroup(el, group) {
        if (!el)
            return
        const photos = group['photos'] || []
        const videos = group['videos'] || []
        if (photos.length) {
            let grid = el.querySelector('.all_group_grid:not(.video_grid)')
            if (!grid) {
                grid = document.createElement('div')
                grid.className = 'photo_grid all_group_grid'
                const videoGrid = el.querySelector('.video_grid')
                if (videoGrid)
                    el.insertBefore(grid, videoGrid)
                else
                    el.appendChild(grid)
            }
            const html = []
            for (let row of photos)
                html.push(this.photoTileHtml(row))
            grid.insertAdjacentHTML('beforeend', html.join(''))
            ThumbQueue.attach(grid)
        }
        if (videos.length) {
            let grid = el.querySelector('.video_grid')
            if (!grid) {
                grid = document.createElement('div')
                grid.className = 'photo_grid video_grid all_group_grid'
                el.appendChild(grid)
            }
            const html = []
            for (let row of videos)
                html.push(videoTileHtml(this, row))
            grid.insertAdjacentHTML('beforeend', html.join(''))
            ThumbQueue.attach(grid)
        }
    }

    photoTileHtml(photo) {
        const desc = photo.description ? photo.description : ''
        const tagsText = (photo.tags || []).map(t => '#' + t).join(' ')
        const tpl = this.tplOpen('w_photo_tile.html')
        tpl.assign(null, {
            'preview': escapeHtml(photo.preview || photo.url),
            'original': escapeHtml(photo.url),
            'bytes': photo.size ? photo.size : 0,
            'thumb': escapeHtml(photo.thumb),
            'width': photo.width ? photo.width : 0,
            'height': photo.height ? photo.height : 0,
            'name': escapeHtml(photo.name),
            'origName': escapeHtml(photo.origName || ''),
            'description': escapeHtml(desc),
            'tags_text': escapeHtml(tagsText),
            'tags_html': tagsHtml(photo.tags || []),
            'meta': '',
            'canEdit': '',
            'canDelete': '',
            // 11.13: the direct address of the file (its blob name)
            'blobUrl': escapeHtml(photo.blobUrl || ''),
            'date': escapeHtml(photo.dateTaken || ''),
            'camera': escapeHtml(cameraLabel(photo.cameraMake,
                                             photo.cameraModel))})
        if (desc)
            tpl.assign('description', {'description': escapeHtml(desc)})
        if (tagsText)
            tpl.assign('tags', {'tags_text': escapeHtml(tagsText),
                                'tags_html': tagsHtml(photo.tags || [])})
        // 11.2: the caption under the photo: the date of the shot and
        // the camera; a stranger does not see who uploaded the file
        assignTileCaption(tpl, photo, false)
        return tpl.result()
    }

    render() {
        // 21.3: the previous page lets its thumbnail connections go
        ThumbQueue.cancel()
        this.stopLightbox()
        const folder = this.folder
        const folders = folder.folders || []
        const photos = folder.photos || []
        const videos = folder.videos || []
        this.photosTotal = folder.photosTotal || photos.length
        this.videosTotal = folder.videosTotal || videos.length
        let counts = sprintf('%d фото', this.photosTotal)
        if (this.videosTotal)
            counts += sprintf(' \u00b7 %d видео', this.videosTotal)
        // 13.4: the number of subfolders of the shared folder
        const childCount = Number(folder.childCount || folders.length || 0)
        if (childCount)
            counts += sprintf(' \u00b7 %d %s', childCount,
                              pluralRu(childCount, 'подпапка',
                                       'подпапки', 'подпапок'))

        const tpl = this.tplOpen('share_page.html')
        tpl.assign(null)
        tpl.assign('page', {
            'breadcrumbs_html': this.breadcrumbsHtml(),
            'name': escapeHtml(folder.name),
            'photos_count': escapeHtml(counts)})
        if (folder.description) {
            tpl.assign('description', {
                'description': escapeHtml(folder.description)})
        }
        const tags = folder.tags || []
        if (tags.length) {
            tpl.assign('tags')
            for (let tag of tags)
                tpl.assign('tag', {'title': escapeHtml(tag)})
        }
        if (folders.length) {
            tpl.assign('folders_section')
            // 11.25: the card "Смотреть всё" goes first and apart, as on
            // the site: every folder of the shared subtree with its path,
            // its photos and its videos
            if ((folder.allMediaCount || 0) > 0)
                tpl.assign('folder_row',
                           {'html': this.allCardHtml(folder)})
            for (let row of folders) {
                tpl.assign('folder_row',
                           {'html': this.folderCardHtml(row)})
            }
        }
        if (photos.length) {
            tpl.assign('photos_section')
            for (let photo of photos) {
                tpl.assign('photo_row',
                           {'html': this.photoTileHtml(photo)})
            }
        }
        if (videos.length) {
            tpl.assign('videos_section')
            for (let video of videos) {
                tpl.assign('video_row',
                           {'html': videoTileHtml(this, video)})
            }
        }
        if (!folders.length && !photos.length && !videos.length &&
                !this.photosTotal && !this.videosTotal)
            tpl.assign('empty')
        this.photoOffset = photos.length
        this.videoOffset = videos.length
        if (this.photoOffset < this.photosTotal ||
                this.videoOffset < this.videosTotal)
            tpl.assign('more_btn')
        this.div.innerHTML = tpl.result()
        // 21.3: the thumbnails of the page are loaded by the queue
        ThumbQueue.attach(this.div)

        // 21.5: the viewer and PhotoSwipe are loaded on demand (async)
        const grid = document.getElementById('photo_grid')
        if (grid) {
            const token = (this._lightboxToken =
                (this._lightboxToken || 0) + 1)
            lightboxOpen(grid, (lightbox, pswp) =>
                registerViewerUi(lightbox, pswp, this)).then((lightbox) => {
                if (token !== this._lightboxToken || !lightbox) {
                    try { if (lightbox) lightbox.destroy() } catch (err) {}
                    return
                }
                this.lightbox = lightbox
            })
        }
        const videoGrid = document.getElementById('video_grid')
        if (videoGrid && videos.length) {
            this.videoBinder = bindVideoTiles(
                videoGrid, videoItemsFromRows(videos), this)
        }
        this.watchMore()
    }
}


window.addEventListener('load', () => {
    const page = new SharePage()
    window.sharePage = page
    page.init()
})
