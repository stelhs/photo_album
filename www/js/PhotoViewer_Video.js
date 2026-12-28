import { copyLinkOrShow, notify, downloadBlob } from './PhotoViewer.js'
import { closeInfoPanel, infoPanelOpen, syncInfoPanel,
         toggleInfoPanel, visualRect } from './InfoPanel.js'
import { assignTileCaption, captionMetaText } from './Caption.js'
import { tagsHtml } from './Tags.js'
import { layerClose, layerPush } from './NavLayers.js'

// The video viewer (section 10 todo3). Photos and videos are two
// independent streams: only the folder video files get into it.
// Markup - in photo_viewer.html (block video_viewer).

const SWIPE_MIN = 50
const EDGE = 20


// Video duration: "1:23" or "1:02:03"
export function fmtDuration(seconds) {
    const total = Math.round(Number(seconds) || 0)
    if (total <= 0)
        return ''
    const h = Math.floor(total / 3600)
    const m = Math.floor((total % 3600) / 60)
    const s = total % 60
    const pad = (n) => (n < 10 ? '0' + n : '' + n)
    if (h > 0)
        return h + ':' + pad(m) + ':' + pad(s)
    return m + ':' + pad(s)
}


// HTML of a video tile (w_video_tile.html). provider - ui or the
// Share page (the template supplier).
export function videoTileHtml(provider, row) {
    const tpl = provider.tplOpen('w_video_tile.html')
    const desc = row['description'] ? row['description'] : ''
    const tagsText = (row['tags'] || []).map(t => '#' + t).join(' ')
    const duration = row['duration'] || 0
    const durationText = fmtDuration(duration)
    tpl.assign(null, {
        'hash': escapeHtml(row['hash']),
        'url': escapeHtml(row['url'] || ('/api/media/' + row['hash'])),
        'poster': escapeHtml(row['poster'] || ''),
        'duration': escapeHtml(String(duration)),
        'duration_text': escapeHtml(durationText),
        'name': escapeHtml(row['name']),
        'size_text': escapeHtml(formatSize(row['size'] || 0)),
        'description': escapeHtml(desc),
        'tags_text': escapeHtml(tagsText),
        'tags_html': tagsHtml(row['tags'] || [])})
    if (row['poster'])
        tpl.assign('poster_img', {'poster_url': escapeHtml(row['poster'])})
    else
        tpl.assign('poster_placeholder')
    if (durationText)
        tpl.assign('duration', {'duration_text': escapeHtml(durationText)})
    if (desc)
        tpl.assign('description', {'description': escapeHtml(desc)})
    if (tagsText)
        tpl.assign('tags', {'tags_text': escapeHtml(tagsText),
                            'tags_html': tagsHtml(row['tags'] || [])})
    // 11.2: the caption under the poster: the date of the recording, the
    // camera and who added the file
    assignTileCaption(tpl, row, !provider.sharePage)
    return tpl.result()
}


// The video list for the viewer from the API answer rows (folder.videos).
// folderPath - the folder of the page (11.12: the address of the site page
// with this video); the rows of the "Status" page carry their own folders
export function videoItemsFromRows(rows, folderPath='') {
    const items = []
    for (let row of rows || []) {
        if (!row || !row['hash'])
            continue
        if (row['kind'] && row['kind'] != 'video')
            continue
        const rowFolders = row['folders'] || []
        const firstFolder = (rowFolders[0] || {})['path'] || ''
        items.push({
            'hash': row['hash'],
            'name': row['name'] || '',
            'origName': row['origName'] || row['name'] || '',
            'url': row['url'] || ('/api/media/' + row['hash']),
            'poster': row['poster'] || '',
            'duration': row['duration'] || 0,
            'size': row['size'] || 0,
            'description': row['description'] || '',
            'tags': row['tags'] || [],
            'hasMeta': !!row['hasMeta'],
            'dateRecorded': row['dateRecorded'] || '',
            'cameraMake': row['cameraMake'] || '',
            'cameraModel': row['cameraModel'] || '',
            // 11.13: the direct address of the file (/photos/<hash>.<ext>)
            'blobUrl': row['blobUrl'] || '',
            'folderPath': folderPath || firstFolder})
    }
    return items
}


function videoViewerHtml(provider, multi) {
    const tpl = provider.tplOpen('photo_viewer.html')
    tpl.assign(null)
    tpl.assign('video_viewer')
    tpl.assign('video')
    tpl.assign('error_text')
    tpl.assign('error_download_btn')
    if (multi) {
        tpl.assign('nav_left')
        tpl.assign('nav_right')
    }
    tpl.assign('duration')
    tpl.assign('caption_meta')
    tpl.assign('info_btn', {
        'info_icon': provider.tplRender('photo_viewer.html',
                                        'info_icon')})
    tpl.assign('download_btn', {
        'download_icon': provider.tplRender('photo_viewer.html',
                                            'download_icon')})
    tpl.assign('share_btn', {
        'share_icon': provider.tplRender('photo_viewer.html', 'share_icon')})
    // 11.12/11.13: the two copy buttons: the address of the site page with
    // this video and the direct address of the file; the share page has no
    // page of the site, so it gets the direct address only
    if (!(provider && provider.sharePage)) {
        tpl.assign('link_btn', {
            'link_icon': provider.tplRender('photo_viewer.html',
                                            'link_icon')})
    }
    tpl.assign('blob_btn', {
        'blob_icon': provider.tplRender('photo_viewer.html', 'blob_icon')})
    return tpl.result()
}


// 11.12: the address of the site page that opens this folder with this
// video on the screen
export function videoSiteAddress(item) {
    const path = String((item && item.folderPath) || '')
    return window.location.origin + window.location.pathname +
           mklink('folder', {'path': path, 'video': item.hash})
}


// 11.13: the direct address of the file (/photos/<hash>.<ext>)
export function videoBlobAddress(item) {
    const blobUrl = item && item.blobUrl ? String(item.blobUrl) : ''
    if (!blobUrl)
        return ''
    return window.location.origin + blobUrl
}


function downloadUrl(item) {
    const url = item.url || ('/api/media/' + item.hash)
    const sep = url.indexOf('?') >= 0 ? '&' : '?'
    return url + sep + 'download=1&name=' +
           encodeURIComponent(item.name || item.hash)
}


function captionText(item) {
    const name = item.name || item.origName || 'video'
    const desc = String(item.description || '').trim()
    if (desc)
        return name + ' — ' + desc
    return name
}


/**
 * The video viewer of the SPA: the player with Range requests, the
 *  caption, the round buttons in the top right corner (share, info,
 *  download, close), the swipe and keyboard navigation.
 */
class VideoViewer {
    constructor(el, items, index, options) {
        this.el = el
        this.items = items
        this.index = 0
        this.options = options || {}
        this.video = $$('video_viewer_player')
        this.error = $$('video_viewer_error')
        this.errorDownload = $$('video_viewer_error_download')
        this.caption = $$('video_viewer_caption')
        this.captionMeta = $$('video_viewer_caption_meta')
        this.duration = $$('video_viewer_duration')
        this.info = $$('video_viewer_info')
        this.download = $$('video_viewer_download')
        this.share = $$('video_viewer_share')
        this.link = $$('video_viewer_link')
        this.blobLink = $$('video_viewer_blob')
        this.note = $$('video_viewer_note')
        this.stage = $$('video_viewer_stage')
        this.touch = null
        this.bind()
        this.bindViewport()
        document.body.classList.add('video_viewer_open')
        this.show(index)
    }

    bind() {
        this.onKey = (e) => {
            if (e.key == 'Escape') {
                e.preventDefault()
                this.close()
            } else if (e.key == 'ArrowLeft') {
                e.preventDefault()
                this.prev()
            } else if (e.key == 'ArrowRight') {
                e.preventDefault()
                this.next()
            }
        }
        document.addEventListener('keydown', this.onKey)
        const closeBtn = $$('video_viewer_close')
        if (closeBtn)
            closeBtn.addEventListener('click', (e) => {
                e.preventDefault()
                this.close()
            })
        const left = $$('video_nav_left')
        if (left)
            left.addEventListener('click', (e) => {
                e.preventDefault()
                e.stopPropagation()
                this.prev()
            })
        const right = $$('video_nav_right')
        if (right)
            right.addEventListener('click', (e) => {
                e.preventDefault()
                e.stopPropagation()
                this.next()
            })
        // 10.10: like in the photo viewer, a tap on the shaded area
        // (not on the video itself and not on the buttons) closes the
        // viewer
        this.el.addEventListener('click', (e) => {
            if (e.target === this.el || e.target === this.stage)
                this.close()
        })
        if (this.info)
            this.info.addEventListener('click', (e) => {
                e.preventDefault()
                e.stopPropagation()
                const item = this.items[this.index]
                if (!item || !item.hasMeta)
                    return
                toggleInfoPanel(this.options['provider'] || window.ui,
                                item.hash, 'video')
            })
        if (this.download)
            this.download.addEventListener('click', (e) => e.stopPropagation())
        if (this.share)
            this.share.addEventListener('click', (e) => {
                e.preventDefault()
                this.shareCurrent()
            })
        // 11.12: the address of the site page: this folder with this video
        if (this.link)
            this.link.addEventListener('click', (e) => {
                e.preventDefault()
                e.stopPropagation()
                const item = this.items[this.index]
                if (!item)
                    return
                copyLinkOrShow(videoSiteAddress(item),
                               'Ссылка на видео:')
            })
        // 11.13: the direct address of the file
        if (this.blobLink)
            this.blobLink.addEventListener('click', (e) => {
                e.preventDefault()
                e.stopPropagation()
                const item = this.items[this.index]
                if (!item)
                    return
                copyLinkOrShow(videoBlobAddress(item), 'Адрес файла:')
            })
        if (this.video)
            this.video.addEventListener('error', () => this.showError())
        if (this.stage) {
            this.stage.addEventListener('touchstart', (e) => this.touchStart(e),
                                        {passive: true})
            this.stage.addEventListener('touchmove', (e) => this.touchMove(e),
                                        {passive: false})
            this.stage.addEventListener('touchend', (e) => this.touchEnd(e),
                                        {passive: true})
        }
    }

    // The viewer is fitted to the visual viewport, like the photo viewer
    // (PhotoViewer.applyViewport): on Android Chrome with "Desktop site"
    // the layout viewport is much wider than the screen and the page is
    // zoomed, so width: 100% would put the viewer far outside the screen.
    fitViewport() {
        const rect = visualRect()
        if (!this.el || !rect)
            return
        this.el.style.left = rect.left + 'px'
        this.el.style.top = rect.top + 'px'
        this.el.style.width = rect.width + 'px'
        this.el.style.height = rect.height + 'px'
    }

    bindViewport() {
        this.onViewport = () => this.fitViewport()
        const vv = window.visualViewport
        if (vv) {
            vv.addEventListener('resize', this.onViewport)
            vv.addEventListener('scroll', this.onViewport)
        }
        window.addEventListener('resize', this.onViewport)
        window.addEventListener('scroll', this.onViewport)
        this.fitViewport()
    }

    unbindViewport() {
        const vv = window.visualViewport
        if (vv && this.onViewport) {
            vv.removeEventListener('resize', this.onViewport)
            vv.removeEventListener('scroll', this.onViewport)
        }
        if (this.onViewport) {
            window.removeEventListener('resize', this.onViewport)
            window.removeEventListener('scroll', this.onViewport)
        }
        this.onViewport = null
    }

    touchStart(e) {
        if (!e.touches || e.touches.length != 1) {
            this.touch = null
            return
        }
        const t = e.touches[0]
        this.touch = {'x': t.clientX, 'y': t.clientY,
                      'edge': (t.clientX < EDGE ||
                               t.clientX > window.innerWidth - EDGE)}
    }

    touchMove(e) {
        if (!this.touch || this.touch.edge || !e.touches ||
                e.touches.length != 1)
            return
        const t = e.touches[0]
        const dx = Math.abs(t.clientX - this.touch.x)
        const dy = Math.abs(t.clientY - this.touch.y)
        // 10.6: a horizontal swipe is not given to the page
        if (dx > 10 && dx > dy && e.cancelable)
            e.preventDefault()
    }

    touchEnd(e) {
        if (!this.touch)
            return
        const touch = this.touch
        this.touch = null
        if (touch.edge || this.items.length < 2)
            return
        const t = (e.changedTouches && e.changedTouches[0]) ?
            e.changedTouches[0] : null
        if (!t)
            return
        const dx = t.clientX - touch.x
        const dy = t.clientY - touch.y
        if (Math.abs(dx) < SWIPE_MIN || Math.abs(dx) < Math.abs(dy))
            return
        if (dx < 0)
            this.next()
        else
            this.prev()
    }

    showError() {
        if (this.video)
            this.video.style.display = 'none'
        if (this.error)
            this.error.style.display = 'flex'
    }

    hideError() {
        if (this.video)
            this.video.style.display = ''
        if (this.error)
            this.error.style.display = 'none'
    }

    show(index) {
        if (!this.items.length)
            return
        const total = this.items.length
        let i = Number(index) || 0
        i = ((i % total) + total) % total
        this.index = i
        const item = this.items[i]
        if (this.video) {
            // 10.5: the previous video is stopped and its source reset
            try {
                this.video.pause()
                this.video.removeAttribute('src')
                this.video.load()
            } catch (err) {}
        }
        this.hideError()
        if (this.video) {
            if (item.poster)
                this.video.setAttribute('poster', item.poster)
            else
                this.video.removeAttribute('poster')
            this.video.src = item.url
            try { this.video.load() } catch (err) {}
        }
        if (this.caption)
            this.caption.textContent = captionText(item)
        const metaLine = captionMetaText(item.dateRecorded, item.cameraMake,
                                         item.cameraModel)
        if (this.captionMeta)
            this.captionMeta.textContent = metaLine
        if (this.info) {
            this.info.style.display = item.hasMeta ? '' : 'none'
            syncInfoPanel(this.options['provider'] || window.ui,
                          item.hasMeta ? item.hash : '', 'video')
        }
        if (this.duration)
            this.duration.textContent = fmtDuration(item.duration)
        const dl = downloadUrl(item)
        if (this.download) {
            this.download.setAttribute('href', dl)
            this.download.setAttribute('download', item.name || 'video')
        }
        if (this.errorDownload)
            this.errorDownload.setAttribute('href', dl)
        const shareMax = Number(this.options['shareMaxSize'] || 0)
        const size = Number(item.size || 0)
        const tooBig = shareMax > 0 && size > shareMax
        if (this.share)
            this.share.style.display = tooBig ? 'none' : ''
        if (this.note)
            this.note.style.display = tooBig ? 'block' : 'none'
        const left = $$('video_nav_left')
        const right = $$('video_nav_right')
        if (left)
            left.style.display = total > 1 ? '' : 'none'
        if (right)
            right.style.display = total > 1 ? '' : 'none'
    }

    prev() {
        this.show(this.index - 1)
    }

    next() {
        this.show(this.index + 1)
    }

    async shareCurrent() {
        const item = this.items[this.index]
        if (!item)
            return
        const name = item.name || (item.hash + '.mp4')
        const title = item.name || 'video'
        const text = captionText(item)
        let blob
        try {
            const resp = await fetch(item.url, {credentials: 'same-origin'})
            if (!resp.ok)
                throw new Error('HTTP ' + resp.status)
            blob = await resp.blob()
        } catch (err) {
            notify('Не удалось получить видео: ' + (err.message || err))
            return
        }
        const type = blob.type || 'video/mp4'
        const file = new File([blob], name, {type: type})
        if (navigator.canShare && navigator.canShare({files: [file]})) {
            try {
                await navigator.share({files: [file], title: title,
                                       text: text})
                return
            } catch (err) {
                if (err && err.name === 'AbortError')
                    return
            }
        }
        downloadBlob(blob, name)
        notify('Файл сохранён в «Загрузки» - поделиться можно из галереи')
    }

    // fromHistory: closed by the Back button of the browser
    close(fromHistory=false) {
        if (this.video) {
            try {
                this.video.pause()
                this.video.removeAttribute('src')
                this.video.load()
            } catch (err) {}
        }
        document.removeEventListener('keydown', this.onKey)
        this.unbindViewport()
        closeInfoPanel()
        document.body.classList.remove('video_viewer_open')
        if (this.el && this.el.parentNode)
            this.el.parentNode.removeChild(this.el)
        // 24.9: Back closes the video viewer
        if (!fromHistory)
            layerClose('videoViewer')
    }
}


// Open the video viewer on item index of the items list.
// options: {shareMaxSize: bytes (10.7.3)}
export function openVideoViewer(items, index, provider, options={}) {
    if (!items || !items.length)
        return null
    options = Object.assign({'provider': provider}, options)
    if (window.videoViewer) {
        try { window.videoViewer.close() } catch (err) {}
        window.videoViewer = null
    }
    const html = videoViewerHtml(provider, items.length > 1)
    const holder = document.createElement('div')
    holder.innerHTML = html
    const el = holder.firstElementChild
    if (!el)
        return null
    document.body.appendChild(el)
    const viewer = new VideoViewer(el, items, index, options)
    window.videoViewer = viewer
    // 24.9: the video viewer is a layer of the browser history
    layerPush('videoViewer', () => viewer.close(true))
    return viewer
}


// A click on a .video_tile opens the viewer on the right video
export function bindVideoTiles(container, items, provider, options={}) {
    if (!container)
        return null
    const handler = (e) => {
        let el = e.target
        while (el && el !== container &&
               !(el.classList && el.classList.contains('video_tile')))
            el = el.parentElement
        if (!el || el === container)
            return
        const hash = el.dataset ? el.dataset.hash : ''
        let index = 0
        for (let i = 0; i < items.length; i++) {
            if ((items[i].hash || '') == hash) {
                index = i
                break
            }
        }
        e.preventDefault()
        openVideoViewer(items, index, provider, options)
    }
    container.addEventListener('click', handler)
    return {'destroy': () => container.removeEventListener('click', handler)}
}
