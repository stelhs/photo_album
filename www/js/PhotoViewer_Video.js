import { copyLinkOrShow, notify, downloadBlob } from './PhotoViewer.js'
import { closeInfoPanel, infoPanelOpen, syncInfoPanel,
         toggleInfoPanel, visualRect } from './InfoPanel.js'
import { assignTileCaption, cameraLabel, fmtShortDate } from './Caption.js'
import { tagsHtml } from './Tags.js'
import { layerClose, layerPush } from './NavLayers.js'

// The video viewer (section 10 todo3). Photos and videos are two
// independent streams: only the folder video files get into it.
// Markup - in photo_viewer.html (block video_viewer).

const SWIPE_MIN = 50
const EDGE = 20
// 12.12: how many seconds one press of the arrow keys moves the video
const SEEK_SECONDS = 5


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


// 12.8: the codec of a video as people read it ("h264" -> "H.264");
// an unknown codec is printed as the metadata names it
export function codecLabel(codec) {
    const key = String(codec || '').trim().toLowerCase()
    if (!key)
        return ''
    return CODEC_LABELS[key] || String(codec).trim()
}


// 12.8: the container of a video as people read it ("avi" -> "AVI")
export function containerLabel(container) {
    const key = String(container || '').trim()
    if (!key)
        return ''
    return key.toUpperCase()
}


const CODEC_LABELS = {
    'h264': 'H.264', 'hevc': 'H.265', 'vp8': 'VP8', 'vp9': 'VP9',
    'av1': 'AV1', 'mjpeg': 'MJPEG', 'mpeg1video': 'MPEG-1',
    'mpeg2video': 'MPEG-2', 'mpeg4': 'MPEG-4', 'msmpeg4v2': 'MS MPEG-4',
    'msmpeg4v3': 'MS MPEG-4', 'wmv1': 'WMV1', 'wmv2': 'WMV2',
    'wmv3': 'WMV3', 'theora': 'Theora', 'flv1': 'FLV1'}


// 12.8: the second line of the video bar: the date of the file's own
// metadata, the camera, the container, the codec and the size of the
// frame - "25.11.2026 \u00b7 AVI \u00b7 MJPEG \u00b7 1280\u00d7720"
export function videoMetaText(item) {
    const parts = []
    const date = fmtShortDate(item && item.dateRecorded)
    if (date)
        parts.push(date)
    const camera = cameraLabel(item && item.cameraMake,
                               item && item.cameraModel)
    if (camera)
        parts.push(camera)
    const container = containerLabel(item && item.container)
    if (container)
        parts.push(container)
    const codec = codecLabel(item && item.codec)
    if (codec)
        parts.push(codec)
    const width = Number((item && item.width) || 0)
    const height = Number((item && item.height) || 0)
    if (width > 0 && height > 0)
        parts.push(width + '\u00d7' + height)
    return parts.join(' \u00b7 ')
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
            // 12.8: the codec, the container and the frame size for the
            // caption of the viewer
            'codec': row['codec'] || '',
            'container': row['container'] || '',
            'width': row['width'] || 0,
            'height': row['height'] || 0,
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
    // 12.8: the line of the video (date, container, codec, frame size);
    // the block is not "caption_meta": that name belongs to the photo
    // caption, and a repeated block name is taken from the top of the file
    tpl.assign('video_meta')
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
    return sitePageBase() +
           mklink('folder', {'path': path, 'video': item.hash})
}


// 11.13: the direct address of the file (/photos/<hash>.<ext>)
export function videoBlobAddress(item) {
    const blobUrl = item && item.blobUrl ? String(item.blobUrl) : ''
    if (!blobUrl)
        return ''
    return siteOrigin() + blobUrl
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
        this.errorConvert = $$('video_viewer_error_convert')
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
        // 12.8: the viewer takes the focus at once: the keys (F, Escape,
        // arrows) work without a click into the player first
        try {
            if (this.el && this.el.focus)
                this.el.focus()
        } catch (err) {}
        this.show(index)
    }

    bind() {
        this.onKey = (e) => {
            const key = e.key
            if (key == 'Escape') {
                // 12.8: Escape leaves the full screen first and keeps
                // the viewer open; the next Escape closes it
                if (document.fullscreenElement) {
                    e.preventDefault()
                    this.toggleFullscreen(false)
                    return
                }
                e.preventDefault()
                this.close()
            } else if (key == 'f' || key == 'F' ||
                           key == '\u0430' || key == '\u0410') {
                // 12.8: F switches the viewer to the full screen and
                // back (on the Russian layout the same key gives "а")
                e.preventDefault()
                this.toggleFullscreen()
            } else if (key == 'ArrowLeft') {
                // 12.12: the arrows move the position of the video (its
                // scroll bar) instead of switching the videos (the
                // owner's requirement); the arrows on the screen and a
                // swipe still go to the previous / next video
                e.preventDefault()
                this.seekBy(-SEEK_SECONDS)
            } else if (key == 'ArrowRight') {
                e.preventDefault()
                this.seekBy(SEEK_SECONDS)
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
                const url = videoSiteAddress(item)
                if (url)
                    copyLinkOrShow(url, 'Ссылка на видео:', this.link)
                else
                    notify('Не удалось скопировать ссылку')
            })
        // 11.13: the direct address of the file
        if (this.blobLink)
            this.blobLink.addEventListener('click', (e) => {
                e.preventDefault()
                e.stopPropagation()
                const item = this.items[this.index]
                if (!item)
                    return
                const url = videoBlobAddress(item)
                // 11.13: an empty address is never "copied": a silent
                // success with an empty clipboard was the bug
                if (url)
                    copyLinkOrShow(url, 'Адрес файла:', this.blobLink)
                else
                    notify('Не удалось скопировать ссылку')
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

    // 12.12: moves the video forward (or back) by the given number of
    // seconds; does nothing while the duration is not known yet
    seekBy(seconds) {
        const video = this.video
        if (!video)
            return
        const duration = Number(video.duration)
        if (!isFinite(duration) || duration <= 0)
            return
        let time = Number(video.currentTime || 0) + seconds
        if (time < 0)
            time = 0
        if (time > duration)
            time = duration
        try {
            video.currentTime = time
        } catch (err) {}
    }

    // 12.8: the full screen of the viewer (the video with its caption
    // and buttons): F on the keyboard, Escape leaves it first
    toggleFullscreen(force) {
        const el = this.el
        if (!el || !document.fullscreenEnabled)
            return
        const want = (force === undefined) ?
            !document.fullscreenElement : !!force
        try {
            if (want) {
                const req = el.requestFullscreen || el.webkitRequestFullscreen
                if (req)
                    req.call(el)
            } else if (document.exitFullscreen) {
                document.exitFullscreen()
            }
        } catch (err) {}
    }

    showError() {
        if (this.video)
            this.video.style.display = 'none'
        if (this.error)
            this.error.style.display = 'flex'
        // 12.10: the conversion of this video may be running or queued
        this.loadConvertState(this.items[this.index])
    }

    // 12.10: one request tells whether the background conversion works
    // on this video (todo6 2.9); no timer is started here - the poll
    // belongs to the «Статус» page only
    async loadConvertState(item) {
        if (!this.errorConvert || !item || !item.hash)
            return
        if (this.errorConvert.style.display != 'block') {
            this.errorConvert.textContent = ''
            this.errorConvert.style.display = 'none'
        }
        const hash = item.hash
        try {
            const resp = await fetch('/api/videoconvert/state?hash=' +
                                     encodeURIComponent(hash),
                                     {credentials: 'same-origin'})
            if (!resp.ok)
                return
            const data = await resp.json()
            const now = this.items[this.index] || {}
            if (now.hash != hash || !this.errorConvert)
                return
            const text = (data && data['text']) || ''
            this.errorConvert.textContent = text
            this.errorConvert.style.display = text ? 'block' : 'none'
        } catch (err) {}
    }

    hideError() {
        if (this.video)
            this.video.style.display = ''
        if (this.error)
            this.error.style.display = 'none'
        if (this.errorConvert) {
            this.errorConvert.textContent = ''
            this.errorConvert.style.display = 'none'
        }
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
        const metaLine = videoMetaText(item)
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
