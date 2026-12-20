import { StrontiumTpl } from './StrontiumTpl.js'
import { lightboxOpen, registerViewerUi } from './PhotoViewer.js'

// Public folder page (share link /s/TOKEN/relpath, see shareUrl).
// Works without login; navigation stays inside the shared folder (12.2).
// Разметка страницы — в шаблонах share_page.html, w_folder_card_share.html,
// w_photo_tile.html и w_breadcrumbs_share.html (получаются через /api/setup).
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


class SharePage {
    constructor() {
        this.div = document.getElementById('shareContent')
        const loc = parseLocation()
        this.token = loc.token
        this.rel = loc.rel
        this.templates = null
        this.folder = null
        this.lightbox = null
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

    // Шаблоны страницы приходят с сервера (GET /api/setup, без авторизации)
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
        const crumbs = this.folder.breadcrumbs || []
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
            'width': photo.width ? photo.width : 1200,
            'height': photo.height ? photo.height : 1200,
            'name': escapeHtml(photo.name),
            'origName': escapeHtml(photo.origName || ''),
            'description': escapeHtml(desc),
            'tags_text': escapeHtml(tagsText)})
        if (desc)
            tpl.assign('description', {'description': escapeHtml(desc)})
        if (tagsText)
            tpl.assign('tags', {'tags_text': escapeHtml(tagsText)})
        return tpl.result()
    }

    render() {
        this.stopLightbox()
        const folder = this.folder
        const rel = folder['path'] || ''
        const folders = folder.folders || []
        const photos = folder.photos || []

        const tpl = this.tplOpen('share_page.html')
        tpl.assign(null)
        tpl.assign('page', {
            'breadcrumbs_html': this.breadcrumbsHtml(),
            'name': escapeHtml(folder.name),
            'photos_count': photos.length})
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
        if (rel) {
            const parentRel = (folder['parentPath'] === null ||
                               folder['parentPath'] === undefined) ?
                '' : folder['parentPath']
            tpl.assign('parent_nav',
                       {'parent_rel': escapeHtml(parentRel)})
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
        if (!folders.length && !photos.length)
            tpl.assign('empty')
        this.div.innerHTML = tpl.result()

        const grid = document.getElementById('photo_grid')
        if (grid) {
            this.lightbox = lightboxOpen(
                grid, (lightbox, pswp) =>
                    registerViewerUi(lightbox, pswp, this))
        }
    }
}


window.addEventListener('load', () => {
    const page = new SharePage()
    window.sharePage = page
    page.init()
})
