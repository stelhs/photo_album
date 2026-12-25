import { StrontiumTpl } from './StrontiumTpl.js'
import { lightboxOpen, registerViewerUi } from './PhotoViewer.js'
import { bindVideoTiles, videoItemsFromRows, videoTileHtml }
    from './PhotoViewer_Video.js'
import { ArchiveBox } from './Archives_UI.js'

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
        this.div = document.getElementById('shareContent')
        const loc = parseLocation()
        this.token = loc.token
        this.rel = loc.rel
        this.templates = null
        this.folder = null
        this.lightbox = null
        this.videoBinder = null
        this.archiveBox = null
        this.maintenanceTimer = null
        this.wasBusy = false
        window.addEventListener('popstate', () => {
            const cur = parseLocation()
            this.token = cur.token
            this.rel = cur.rel
            this.load()
        })
    }

    async init() {
        await this.load()
        this.startMaintenanceWatch()
    }

    // 17.9/17.10: while a long task runs (a client synchronization
    // too) the site is closed: the share page shows the same
    // "maintenance" screen as the main site and opens by itself when
    // the work is over
    startMaintenanceWatch() {
        if (this.maintenanceTimer)
            return
        this.maintenanceTimer = setInterval(() => this.checkMaintenance(),
                                            2000)
        this.checkMaintenance()
    }

    async checkMaintenance() {
        let data = null
        try {
            const resp = await fetch('/api/task')
            data = await resp.json()
        } catch (err) {
            return
        }
        if (!data || data['status'] != 'ok')
            return
        const busy = !!data['maintenance'] && !data['mine']
        if (busy) {
            this.showMaintenance(data['task'] || {})
            return
        }
        if (this.wasBusy) {
            this.wasBusy = false
            const el = document.getElementById('maintenance_screen')
            if (el && el.parentNode)
                el.parentNode.removeChild(el)
            this.load()
        }
    }

    showMaintenance(task) {
        this.wasBusy = true
        if (!this.templates || document.getElementById('maintenance_screen'))
            return
        const tpl = this.tplOpen('w_maintenance.html')
        tpl.assign(null)
        const title = (task && task['title']) ? task['title'] : ''
        tpl.assign('screen', {
            'title': escapeHtml(title || 'Технические работы'),
            'message': 'Идут технические работы — сайт временно ' +
                       'недоступен. Дождитесь, пожалуйста, их завершения.',
            'hint': 'Страница откроется сама, когда работы закончатся.'})
        const holder = document.createElement('div')
        holder.innerHTML = tpl.result()
        const el = holder.firstElementChild
        if (el)
            document.body.appendChild(el)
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

    async checkJson(url, opts={}) {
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
        try {
            let url = '/api/share/' + encodeURIComponent(this.token)
            if (this.rel)
                url += '?path=' + encodeURIComponent(this.rel)
            const resp = await fetch(url)
            const data = await resp.json()
            if (data['status'] != 'ok') {
                if (data['errCode'] == 'maintenance') {
                    // 17.9: the site is closed while a long task runs
                    this.errorShow('Идут технические работы — сайт ' +
                                   'временно недоступен. Дождитесь, ' +
                                   'пожалуйста, их завершения.')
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
            'url': escapeHtml(photo.url),
            'thumb': escapeHtml(photo.thumb),
            'width': photo.width ? photo.width : 0,
            'height': photo.height ? photo.height : 0,
            'name': escapeHtml(photo.name),
            'origName': escapeHtml(photo.origName || ''),
            'description': escapeHtml(desc),
            'tags_text': escapeHtml(tagsText),
            'meta': '',
            'date': '',
            'camera': ''})
        if (desc)
            tpl.assign('description', {'description': escapeHtml(desc)})
        if (tagsText)
            tpl.assign('tags', {'tags_text': escapeHtml(tagsText)})
        return tpl.result()
    }

    render() {
        this.stopLightbox()
        const folder = this.folder
        const folders = folder.folders || []
        const photos = folder.photos || []
        const videos = folder.videos || []
        let counts = sprintf('%d фото', photos.length)
        if (videos.length)
            counts += sprintf(' \u00b7 %d видео', videos.length)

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
        if (!folders.length && !photos.length && !videos.length)
            tpl.assign('empty')
        this.div.innerHTML = tpl.result()

        const grid = document.getElementById('photo_grid')
        if (grid) {
            this.lightbox = lightboxOpen(
                grid, (lightbox, pswp) =>
                    registerViewerUi(lightbox, pswp, this))
        }
        const videoGrid = document.getElementById('video_grid')
        if (videoGrid && videos.length) {
            this.videoBinder = bindVideoTiles(
                videoGrid, videoItemsFromRows(videos), this)
        }
    }
}


window.addEventListener('load', () => {
    const page = new SharePage()
    window.sharePage = page
    page.init()
})
