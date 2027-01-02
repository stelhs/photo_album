import { ModuleBase } from './ModuleBase.js'
import { Ui } from './Ui.js'
import { assignTileCaption, cameraLabel } from './Caption.js'
import { tagsHtml } from './Tags.js'
import { ThumbQueue } from './ThumbQueue.js'
import { mediaHashOfUrl } from './PhotoViewer.js'
import { openVideoViewer, videoItemsFromRows, videoTileHtml }
    from './PhotoViewer_Video.js'


/**
 * 11.25: the page "Смотреть всё" (#all?path=...): every folder of the
 *  subtree of the folder, one after another (the folder itself first,
 *  then the subfolders by their names) - the path of the folder, its
 *  photos, then its videos (w_all_group.html).
 *
 *  A click on a photo opens the viewer of all photos of the subtree
 *  (ModuleBase.onViewAll, the slides come from /api/folder/all-photos),
 *  a click on a video opens the video viewer of all videos of the
 *  subtree (/api/folder/all-videos).
 */
export class ModAll extends ModuleBase {
    static PAGE = 100

    constructor(ui) {
        super(ui, 'all', 'Смотреть всё')
        this.path = ''
        this.folder = null
        this.groups = []
        this.total = 0
        this.loaded = 0
        this.loadingMore = false
        this.moreObserver = null
        // 11.25: the videos of the whole subtree handed to the video
        // viewer on the first click (null until then)
        this.videoItems = null
        this.lightbox = null
    }

    async html(args) {
        this.stopLightbox()
        this.stopMore()
        this.path = args['path'] || ''
        this.folder = null
        this.groups = []
        this.total = 0
        this.loaded = 0
        this.loadingMore = false
        this.videoItems = null
        const resp = await this.ui.requestGet('/api/folder/all-media', {
            'path': this.path, 'offset': 0, 'limit': ModAll.PAGE})
        this.path = resp['path'] || this.path
        this.folder = resp['folder'] || {}
        this.total = resp['total'] || 0
        this.groups = resp['groups'] || []
        this.loaded = this.rowCount(this.groups)
        const tpl = this.ui.tplOpen('mod_all.html')
        tpl.assign(null, {
            'breadcrumbs_html': breadcrumbsHtml(this.ui, this.folder),
            'meta': escapeHtml(this.totalText(resp))})
        if (this.groups.length) {
            tpl.assign('groups')
            for (let group of this.groups)
                tpl.assign('group_row', {'html': this.groupHtml(group)})
        } else {
            tpl.assign('empty')
        }
        if (this.loaded < this.total)
            tpl.assign('more_btn')
        const result = tpl.result()
        const openHash = args['photo'] || null
        setTimeout(() => {
            this.bindGroups()
            this.updateMore()
            this.watchMore()
            if (openHash)
                this.onViewAll(openHash)
        }, 0)
        return result
    }

    // 11.25: the counts of the whole walk in the header of the page
    totalText(resp) {
        let text = sprintf('%d фото', resp['photosTotal'] || 0)
        if (resp['videosTotal'])
            text += sprintf(' \u00b7 %d видео', resp['videosTotal'])
        if (this.total)
            text += ' в папках и подпапках'
        return text
    }

    // 11.25: the counts of one folder of the page
    groupMeta(group) {
        let meta = sprintf('%d фото', group['photosTotal'] || 0)
        if (group['videosTotal'])
            meta += sprintf(' \u00b7 %d видео', group['videosTotal'])
        return meta
    }

    // 11.25: the path of a folder of the page: every level is a link
    // (the root of the storage is "Альбомы", a folder opens on its page)
    pathHtml(group) {
        const crumbs = [{'name': 'Альбомы', 'path': null}]
        for (let crumb of (group['breadcrumbs'] || [])) {
            const name = String((crumb && crumb['name']) || '').trim()
            if (name == '' || name == '/')
                continue
            crumbs.push({'name': name, 'path': crumb['path'] || ''})
        }
        let html = ''
        for (let i = 0; i < crumbs.length; i++) {
            const crumb = crumbs[i]
            if (i > 0)
                html += this.ui.tplRender('w_breadcrumbs.html',
                                          'crumb_sep')
            const link = (crumb['path'] === null) ?
                mklink('album_tree') :
                mklink('folder', {'path': crumb['path']})
            html += this.ui.tplRender('w_breadcrumbs.html', 'crumb_link',
                                      {'link': escapeHtml(link),
                                       'title': escapeHtml(crumb['name'])})
        }
        return html
    }

    // 11.25: one folder of the page: its path, its photos, its videos
    groupHtml(group) {
        const tpl = this.ui.tplOpen('w_all_group.html')
        tpl.assign(null, {
            'breadcrumbs_html': this.pathHtml(group),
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
                           {'html': videoTileHtml(this.ui, row)})
        }
        return tpl.result()
    }

    // 11.25: the photo tile of the page: the same tile as on the folder
    // page; a click opens the viewer of all photos of the subtree
    photoTileHtml(photo) {
        const desc = photo['description'] ? photo['description'] : ''
        const tagsText = (photo['tags'] || []).map(t => '#' + t).join(' ')
        const tpl = this.ui.tplOpen('w_photo_tile.html')
        tpl.assign(null, {
            'preview': escapeHtml(photo['preview'] || photo['url']),
            'original': escapeHtml(photo['url']),
            'bytes': photo['size'] ? photo['size'] : 0,
            'thumb': escapeHtml(photo['thumb']),
            'width': photo['width'] ? photo['width'] : 0,
            'height': photo['height'] ? photo['height'] : 0,
            'name': escapeHtml(photo['name']),
            'origName': escapeHtml(photo['origName'] || ''),
            'description': escapeHtml(desc),
            'tags_text': escapeHtml(tagsText),
            'tags_html': tagsHtml(photo['tags'] || []),
            'meta': photo['hasMeta'] ? '1' : '',
            'canEdit': photo['canEdit'] ? '1' : '',
            'canDelete': photo['canDelete'] ? '1' : '',
            'blobUrl': escapeHtml(photo['blobUrl'] || ''),
            'date': escapeHtml(photo['dateTaken'] || ''),
            'camera': escapeHtml(cameraLabel(photo['cameraMake'],
                                             photo['cameraModel']))})
        if (desc)
            tpl.assign('description', {'description': escapeHtml(desc)})
        if (tagsText)
            tpl.assign('tags',
                       {'tags_text': escapeHtml(tagsText),
                        'tags_html': tagsHtml(photo['tags'] || [])})
        assignTileCaption(tpl, photo)
        return tpl.result()
    }

    // 11.25: the clicks of the page: a photo opens the photo viewer of
    // the whole subtree, a video opens the video viewer of it
    bindGroups() {
        for (let box of document.querySelectorAll('#all_groups .all_group')) {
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
        if (hash)
            this.onViewAll(hash)
    }

    // 11.25: the video viewer of the whole subtree, opened on this video
    async openVideo(hash) {
        if (!this.videoItems) {
            try {
                this.videoItems = await this.fetchAllVideos()
            } catch (err) {
                if (err instanceof Ui.AuthError)
                    throw err
                this.ui.topStatus('Не удалось открыть видео: ' +
                                  (err.message || err))
                return
            }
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
        const shareMaxSize =
            (this.ui.config || {})['videoShareMaxSize'] || 0
        openVideoViewer(this.videoItems, index, this.ui,
                        {'shareMaxSize': shareMaxSize})
    }

    async fetchAllVideos() {
        const rows = []
        let offset = 0
        while (true) {
            const resp = await this.ui.requestGet('/api/folder/all-videos', {
                'path': this.path, 'offset': offset, 'limit': 500})
            const page = resp['videos'] || []
            const total = resp['total'] || 0
            for (let row of page)
                rows.push(row)
            offset += page.length
            if (!page.length || offset >= total || offset >= 10000)
                break
        }
        return videoItemsFromRows(rows, this.path || '')
    }

    // 11.25: how many rows (photos and videos) the groups hold
    rowCount(groups) {
        let count = 0
        for (let group of (groups || []))
            count += (group['photos'] || []).length +
                (group['videos'] || []).length
        return count
    }

    // 11.25: the next portion of the rows: the groups go on, and a folder
    // the portion cut in the middle joins its last group
    async loadMore() {
        if (this.loadingMore || this.loaded >= this.total)
            return
        const box = document.getElementById('all_groups')
        if (!box)
            return
        this.loadingMore = true
        try {
            const resp = await this.ui.requestGet('/api/folder/all-media', {
                'path': this.path, 'offset': this.loaded,
                'limit': ModAll.PAGE})
            this.total = resp['total'] || this.total
            const groups = resp['groups'] || []
            if (groups.length)
                this.loaded += this.appendGroups(box, groups)
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            this.ui.topStatus('Не удалось загрузить ещё: ' +
                              (err.message || err))
        } finally {
            this.loadingMore = false
            this.updateMore()
        }
    }

    appendGroups(box, groups) {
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
                const el = box.lastElementChild
                if (el && el.parentNode)
                    el.parentNode.removeChild(el)
                box.insertAdjacentHTML('beforeend', this.groupHtml(last))
            } else {
                this.groups.push(group)
                box.insertAdjacentHTML('beforeend', this.groupHtml(group))
            }
        }
        const fresh = box.lastElementChild
        if (fresh)
            ThumbQueue.attach(fresh)
        this.bindGroups()
        return added
    }

    updateMore() {
        const more = this.loaded < this.total
        const btn = document.getElementById('all_more')
        if (btn && btn.parentNode)
            btn.parentNode.style.display = more ? '' : 'none'
        if (!more)
            this.stopMore()
    }

    // 21.3: the next portion is loaded while scrolling: the button at the
    // end of the list is watched with a margin of one screen
    watchMore() {
        this.stopMore()
        const btn = document.getElementById('all_more')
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

    stopLightbox() {
        // 21.5: a viewer that is still loading (async) is dropped too
        this._lightboxToken = (this._lightboxToken || 0) + 1
        if (this.lightbox) {
            try { this.lightbox.destroy() } catch (err) {}
            this.lightbox = null
        }
    }

    uiEventHandler(evType, evData={}) {
        switch (evType) {
        case 'allMore':
            return this.loadMore()
        }
    }

    eventHandler(type, data) {}
}
