import { StrontiumTpl } from './StrontiumTpl.js'
import { lightboxOpen, registerViewerUi } from './PhotoViewer.js'
import { bindVideoTiles, videoItemsFromRows, videoTileHtml }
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
    return {'token': token, 'rel': rel}
}


function shareUrl(token, rel) {
    let url = '/s/' + encodeURIComponent(token)
    if (rel) {
        const enc = rel.split('/').map(x => encodeURIComponent(x)).join('/')
        url += '/' + enc
    }
    return url
}


function shareGo(el, event) {
    if (event)
        event.preventDefault()
    if (window.sharePage)
        window.sharePage.go(el.dataset.rel || '')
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
        this.templates = null
        this.folder = null
        this.lightbox = null
        this.videoBinder = null
        this.archiveBox = null
        // 17.21: the public page does NOT watch the maintenance state:
        // the share links are served while the storage is actualized or
        // synchronized, so there is nothing to wait out
        window.addEventListener('popstate', () => {
            const cur = parseLocation()
            this.token = cur.token
            this.rel = cur.rel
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

    // 21.3: the next portion of the rows of the shared folder
    async loadMore() {
        if (this.loadingMore || !this.folder)
            return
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
        const more = this.photoOffset < this.photosTotal ||
                     this.videoOffset < this.videosTotal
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

    go(rel) {
        const url = shareUrl(this.token, rel)
        try {
            history.pushState(null, '', url)
        } catch (err) {}
        this.rel = rel || ''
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
