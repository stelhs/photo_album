import { ModuleBase } from './ModuleBase.js'
import { Ui } from './Ui.js'
import { assignTileCaption, cameraLabel } from './Caption.js'
import { lightboxOpen, registerViewerUi } from './PhotoViewer.js'
import { bindVideoTiles, videoItemsFromRows, videoTileHtml }
    from './PhotoViewer_Video.js'
import { ArchiveBox, assignArchiveButtons, buildingArchive }
    from './Archives_UI.js'
import { tagsHtml, tagLink } from './Tags.js'
import { ThumbQueue } from './ThumbQueue.js'


/**
 * Page of the albums tree (#album_tree): the list of the root and the
 *  subfolders, creation of a folder, the share link of a folder.
 *  A UI module of the SPA: extends ModuleBase, refreshed by polling.
 */
export class ModAlbumTree extends ModuleBase {
    // 21.3: the rows of a long folder come in portions of PAGE rows
    static PAGE = 100
    // 11.11: how many columns of the folder cards THIS browser shows
    // (a computer may want three, a phone one): it is the storage of the
    // browser, not of the user
    static COLUMNS_KEY = 'pa_album_columns'

    constructor(ui) {
        super(ui, 'album_tree', 'Альбомы')
        this.path = ''
        this.folder = null
        // 21.3: how many rows of the folder are in the DOM now
        this.photoOffset = 0
        this.videoOffset = 0
        this.photosTotal = 0
        this.videosTotal = 0
        this.loadingMore = false
        this.moreObserver = null
        this.lightbox = null
        this.videoBinder = null
        this.archiveBox = null
        this.sharePath = null
        this.archives = {'photos': null, 'videos': null}
    }

    async html(args) {
        this.stopLightbox()
        this.stopVideos()
        this.stopMore()
        this.path = args['path'] || ''
        const resp = await this.ui.requestGet('/api/folder', {
            'path': this.path, 'offset': 0, 'limit': ModAlbumTree.PAGE})
        const folder = resp['folder']
        this.folder = folder
        this.path = folder['path'] || ''
        this.photosTotal = folder['photosTotal'] || 0
        this.videosTotal = folder['videosTotal'] || 0

        const folders = folder['folders'] || []
        const photos = folder['photos'] || []
        const videos = folder['videos'] || []

        const tpl = this.ui.tplOpen('mod_album_tree.html')
        // 11.11: how many columns of the folder cards the user chose
        // (1 by default, kept in the options of the user in users.json)
        tpl.assign(null, {'breadcrumbs_html':
            breadcrumbsHtml(this.ui, folder),
            'cols': this.columns()})
        // 10.4.1: the header of the opened folder - its name, description
        // and the counters "N фото · M видео · K подпапок" (the same line
        // as on the folder page); the root level has no header
        if (this.path) {
            tpl.assign('folder_header', {
                'name': escapeHtml(folder['name']),
                'description': escapeHtml(folder['description'] || ''),
                'meta': escapeHtml(this.folderMeta(folder))})
            if (folder['description']) {
                tpl.assign('description',
                           {'description': escapeHtml(folder['description'])})
            }
        }

        if (folder['canCreate'])
            tpl.assign('create_btn')
        // 20.3: a link lives a limited time (shareLifetime). A revoked
        // or expired link is not shown - the "Share" button appears
        // again instead (it will create a new link)
        const shareActive = !!folder['shareToken'] &&
            !!folder['shareActive']
        if (this.path && folder['canModify']) {
            tpl.assign('delete_btn')
            // 11.8: the edit page remembers where it was opened from:
            // saving or cancelling comes back to this section
            tpl.assign('edit_btn', {
                'edit_link': escapeHtml(
                    mklink('folder', {'path': this.path, 'edit': '1',
                                      'from': 'album_tree'}))})
            if (!shareActive &&
                    folder['privacy'] != 'superPrivate')
                tpl.assign('share_btn')
        }
        if (folder['hiddenContent'])
            tpl.assign('hidden_warning')
        tpl.assign('share_box')

        // 14.2.4: folder archives - "Pack" or a ready archive frame.
        // 21.3: the rows come with the folder JSON (no second request)
        const archives = this.folderArchives(folder)
        this.archives = assignArchiveButtons(
            tpl, archives, this.path,
            {'photos': folder['photoCount'] || 0,
             'videos': folder['videoCount'] || 0})
        if (folders.length) {
            tpl.assign('folders_section')
            // 11.24: the card "Смотреть всё" goes FIRST and apart from
            // the folder cards: its own row above them (with a gap and a
            // separating line), then the cards of the subfolders
            if ((folder['allPhotosCount'] || 0) > 0)
                tpl.assign('folder_all_section',
                           {'html': this.allCardHtml(folder)})
            for (let row of folders)
                tpl.assign('folder_row',
                           {'html': this.folderCardHtml(row)})
        }
        if (photos.length) {
            tpl.assign('photos_section')
            for (let photo of photos)
                tpl.assign('photo_row',
                           {'html': this.photoTileHtml(photo)})
        }
        if (videos.length) {
            tpl.assign('videos_section')
            for (let video of videos)
                tpl.assign('video_row',
                           {'html': videoTileHtml(this.ui, video)})
        }
        if (!folders.length && !photos.length && !videos.length)
            tpl.assign(this.path ? 'empty_folder' : 'empty_root')

        this.photoOffset = photos.length
        this.videoOffset = videos.length
        if (this.hasMore())
            tpl.assign('more_btn')

        const result = tpl.result()
        const shareMaxSize =
            (this.ui.config || {})['videoShareMaxSize'] || 0
        const inProgress = buildingArchive(archives, this.path)
        const openIndex = this.pendingOpenIndex
        this.pendingOpenIndex = null
        setTimeout(() => {
            this.initLightbox(openIndex)
            this.initVideos(videos, shareMaxSize)
            this.syncColumns()
            this.watchMore()
            if (inProgress) {
                const boxEl = $$('archive_status')
                if (boxEl)
                    this.attachArchive(boxEl, inProgress)
            }
            if (this.path && shareActive)
                this.showShareBox(this.path, {
                    'link': '/s/' + folder['shareToken'],
                    'shareExpired': folder['shareExpired'],
                    'shareSubfolders':
                        !!folder['shareSubfolders']})
        }, 0)
        return result
    }

    // Folder counters (9.1.5): "N photos · M videos · K subfolders"
    // and the total video size (6.7.2)
    folderMeta(row) {
        let meta = sprintf('%d фото', row['photoCount'])
        if (row['videoCount'])
            meta += sprintf(' \u00b7 %d видео', row['videoCount'])
        if (row['childCount']) {
            meta += sprintf(' \u00b7 %d %s', row['childCount'],
                            pluralRu(row['childCount'], 'подпапка',
                                     'подпапки', 'подпапок'))
        }
        if (row['videoSize'])
            meta += sprintf(' \u00b7 видео %s',
                            formatSize(row['videoSize']))
        return meta
    }

    folderCardHtml(row) {
        const tpl = this.ui.tplOpen('w_folder_card.html')
        tpl.assign(null, {
            'link': escapeHtml(
                mklink('album_tree', {'path': row['path']})),
            'title': escapeHtml(row['name']),
            'meta': escapeHtml(this.folderMeta(row))})
        if (row['cover'])
            tpl.assign('cover_img', {'cover': escapeHtml(row['cover'])})
        else
            tpl.assign('no_cover')
        if (row['description']) {
            tpl.assign('description',
                       {'description': escapeHtml(row['description'])})
        }
        const privacy = row['privacy']
        if (privacy && privacy != 'public') {
            tpl.assign('privacy_badge', {
                'privacy': escapeHtml(privacy),
                'privacy_title': escapeHtml(privacyLabel(privacy))})
        }
        const tags = row['tags'] || []
        if (tags.length) {
            tpl.assign('tags')
            for (let tag of tags)
                tpl.assign('tag', {'title': escapeHtml(tag),
                                   'link': escapeHtml(tagLink(tag))})
        }
        return tpl.result()
    }

    photoTileHtml(photo) {
        const tpl = this.ui.tplOpen('w_photo_tile.html')
        const desc = photo['description'] ? photo['description'] : ''
        const tagsText = (photo['tags'] || []).map(t => '#' + t).join(' ')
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
            // 11.13: the direct address of the file (its blob name)
            'blobUrl': escapeHtml(photo['blobUrl'] || ''),
            'date': escapeHtml(photo['dateTaken'] || ''),
            'camera': escapeHtml(cameraLabel(photo['cameraMake'],
                                             photo['cameraModel']))})
        if (desc)
            tpl.assign('description', {'description': escapeHtml(desc)})
        if (tagsText) {
            tpl.assign('tags',
                       {'tags_text': escapeHtml(tagsText),
                        'tags_html': tagsHtml(photo['tags'] || [])})
        }
        // 11.2: the caption under the photo: the date of the shot, the
        // camera and who added the file
        assignTileCaption(tpl, photo)
        return tpl.result()
    }

    // 11.11: the number of columns of the folder cards (1, 2 or 3) of
    // this browser
    columns() {
        let cols = 1
        try {
            cols = Number(window.localStorage.getItem(
                ModAlbumTree.COLUMNS_KEY) || 1)
        } catch (err) {
            cols = 1
        }
        return (cols >= 1 && cols <= 3) ? cols : 1
    }

    // Marks the button of the current number of columns
    syncColumns() {
        const box = $$('folder_cols')
        if (!box)
            return
        const cols = this.columns()
        for (let btn of box.querySelectorAll('.cols_btn')) {
            const active = Number(btn.dataset['cols'] || 0) == cols
            btn.classList.toggle('active', active)
        }
    }

    // 11.11: the columns of the folder cards are a choice of THIS browser
    // (localStorage): the same user may want three columns on a computer
    // and one on a phone
    onFolderColumns(evData={}) {
        const cols = Number(evData['cols'] || 1)
        const value = (cols >= 1 && cols <= 3) ? cols : 1
        try {
            window.localStorage.setItem(ModAlbumTree.COLUMNS_KEY,
                                        String(value))
        } catch (err) {
            // a browser without localStorage: the choice lives until the
            // page is reloaded
        }
        const list = $$('folder_list')
        if (list) {
            for (let n = 1; n <= 3; n++)
                list.classList.toggle('album_cols_' + n, n == this.columns())
        }
        this.syncColumns()
    }

    stopLightbox() {
        // 21.5: a viewer that is still loading (async) is dropped too
        this._lightboxToken = (this._lightboxToken || 0) + 1
        if (this.lightbox) {
            try { this.lightbox.destroy() } catch (err) {}
            this.lightbox = null
        }
    }

    stopVideos() {
        if (this.videoBinder) {
            try { this.videoBinder.destroy() } catch (err) {}
            this.videoBinder = null
        }
        if (this.archiveBox) {
            this.archiveBox.stop()
            this.archiveBox = null
        }
    }

    // 21.5: the viewer and PhotoSwipe are loaded on demand (async);
    // 11.3.2: the viewer gets the pencil (the photo card) and the bin
    initLightbox(openIndex=null) {
        this.stopLightbox()
        const grid = $$('photo_grid')
        if (!grid)
            return
        const token = (this._lightboxToken = (this._lightboxToken || 0) + 1)
        lightboxOpen(grid, (lightbox, pswp) =>
            registerViewerUi(lightbox, pswp, this.ui, this.viewerOptions())
        ).then((lightbox) => {
            if (token !== this._lightboxToken || !lightbox) {
                try { if (lightbox) lightbox.destroy() } catch (err) {}
                return
            }
            this.lightbox = lightbox
            if (openIndex !== null && openIndex !== undefined &&
                    openIndex >= 0)
                lightbox.loadAndOpen(openIndex)
        })
    }

    initVideos(videos, shareMaxSize) {
        const grid = $$('video_grid')
        if (!grid || !videos.length)
            return
        this.videoBinder = bindVideoTiles(
            grid, videoItemsFromRows(videos, this.path || ''), this.ui,
            {'shareMaxSize': shareMaxSize})
    }

    errorShow(msg) {
        const errDiv = $$('album_tree_error')
        if (errDiv) {
            errDiv.innerHTML = msg ? escapeHtml(msg) : ''
            errDiv.className = msg ? 'error_msg visible' : 'error_msg'
        }
    }

    // 14.2.4: archives of the current folder (one photo and one video).
    // 21.3: they come inside the folder JSON (no second request)
    folderArchives(folder) {
        if (!folder)
            return []
        return folder['archives'] || []
    }

    // 21.3: is there another portion of rows to load
    hasMore() {
        return this.photoOffset < this.photosTotal ||
               this.videoOffset < this.videosTotal
    }

    // 21.3: the next portion of the rows (the "Show more" button and
    // the scroll sentinel both call it)
    async loadMore() {
        if (this.loadingMore || !this.folder)
            return
        if (!this.hasMore())
            return
        this.loadingMore = true
        const offset = Math.min(this.photoOffset, this.videoOffset)
        try {
            const resp = await this.ui.requestGet('/api/folder', {
                'path': this.path, 'offset': offset,
                'limit': ModAlbumTree.PAGE})
            const folder = resp['folder'] || {}
            const photos = folder['photos'] || []
            const videos = folder['videos'] || []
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
                videoHtml.push(videoTileHtml(this.ui, videos[i]))
            }
            const photoGrid = $$('photo_grid')
            if (photoGrid && photoHtml.length) {
                photoGrid.insertAdjacentHTML('beforeend',
                                             photoHtml.join(''))
                ThumbQueue.attach(photoGrid)
            }
            const videoGrid = $$('video_grid')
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
            this.errorShow(err.message || err)
        } finally {
            this.loadingMore = false
            this.updateMore()
        }
    }

    updateMore() {
        const more = this.hasMore()
        const btn = $$('photos_more')
        if (btn && btn.parentNode)
            btn.parentNode.style.display = more ? '' : 'none'
        if (!more)
            this.stopMore()
    }

    // 21.3: the next portion is loaded while scrolling: the button at the
    // end of the list is watched with a margin of one screen
    watchMore() {
        this.stopMore()
        const btn = $$('photos_more')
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

    // Progress of an archive already being built after a page re-render
    attachArchive(boxEl, row) {
        if (!this.archiveBox)
            this.archiveBox = new ArchiveBox(boxEl, {
                'provider': this.ui,
                'onFinish': () => this.onArchiveFinished()})
        this.archiveBox.attach(row['id'], row['name'], row['kind'])
    }

    async onFolderCreate() {
        const name = prompt('Название новой папки')
        if (name === null || !name.trim())
            return
        this.errorShow('')
        try {
            await this.ui.requestPost('/api/folder', {
                'parentPath': this.path, 'name': name.trim()})
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            this.errorShow(err.message || err)
            return
        }
        await this.ui.render()
    }

    async onFolderDelete() {
        const folder = this.folder
        if (!folder)
            return
        let msg = sprintf('Удалить папку «%s» со всем содержимым?',
                          folder['name'])
        if (folder['hiddenContent']) {
            msg += '\n\nВнимание: в папке есть скрытое содержимое'
            if (folder['hiddenPhotos'] !== null &&
                    folder['hiddenPhotos'] !== undefined) {
                msg += sprintf(' (фото: %d, подпапок: %d)',
                               folder['hiddenPhotos'] || 0,
                               folder['hiddenFolders'] || 0)
            }
            msg += '. Оно также будет удалено.'
        }
        if (!confirm(msg))
            return
        this.errorShow('')
        const payload = {'path': this.path}
        if (folder['hiddenContent'])
            payload['force'] = true
        try {
            await this.ui.requestPost('/api/folder/delete', payload)
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            if (err instanceof Ui.NetworkError &&
                    err.errCode == 'confirmRequired') {
                if (!confirm('Внимание: в папке есть скрытое содержимое. ' +
                             'Удалить папку со всем содержимым?'))
                    return
                try {
                    await this.ui.requestPost('/api/folder/delete',
                                              {'path': this.path,
                                               'force': true})
                } catch (err2) {
                    if (err2 instanceof Ui.AuthError)
                        throw err2
                    this.errorShow(err2.message || err2)
                    return
                }
            } else {
                this.errorShow(err.message || err)
                return
            }
        }
        const parentPath = folder['parentPath'] || ''
        const link = parentPath ?
            mklink('album_tree', {'path': parentPath}) :
            mklink('album_tree')
        if (window.location.hash == link)
            await this.ui.render()
        else
            window.location.hash = link
    }

    // 14.2: export the current folder to ZIP through /api/archive
    downloadArchive(kind) {
        const subfoldersEl = $$('download_subfolders')
        const subfolders = subfoldersEl ? !!subfoldersEl.checked : true
        const boxEl = $$('archive_status')
        if (!this.archiveBox)
            this.archiveBox = new ArchiveBox(boxEl, {
                'provider': this.ui,
                'onFinish': () => this.onArchiveFinished()})
        return this.archiveBox.start(kind, this.path, subfolders)
    }

    onDownloadPhotos() {
        return this.downloadArchive('photos')
    }

    onDownloadVideos() {
        return this.downloadArchive('videos')
    }

    // The archive is ready, cancelled or deleted - re-render the page so
    // the toolbar shows the archive frame or "Pack" again
    async onArchiveFinished() {
        await this.ui.render()
    }

    // The "X" next to the archive frame: delete the ready archive
    async onArchiveDelete(evData={}) {
        const kind = evData['kind'] || 'photos'
        const row = (this.archives || {})[kind]
        if (!row)
            return
        if (!confirm('Удалить архив?'))
            return
        this.errorShow('')
        try {
            await this.ui.requestDelete('/api/archive/' +
                                         encodeURIComponent(row['id']))
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            this.errorShow(err.message || err)
            return
        }
        this.archives[kind] = null
        await this.ui.render()
    }

    // 20.2.1, 20.3: share the current folder (the button in the toolbar
    // next to "Delete" and "Edit")
    async onFolderShare(evData={}) {
        const path = evData['path'] || this.path || ''
        if (!path)
            return
        this.errorShow('')
        const subEl = $$('share_subfolders')
        const withSub = subEl ? !!subEl.checked : true
        let resp
        try {
            resp = await this.ui.requestPost('/api/folder/share', {
                'path': path, 'enable': true, 'subfolders': withSub})
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            this.errorShow(err.message || err)
            return
        }
        // After the link is enabled the page is re-rendered: the share
        // block and the "Share" button come from the template
        await this.ui.render()
    }

    showShareBox(path, resp) {
        this.sharePath = path
        const box = $$('folder_share_box')
        const linkEl = $$('folder_share_link')
        const modeEl = $$('folder_share_mode')
        if (linkEl)
            linkEl.textContent = siteOrigin() +
                (resp['link'] || ('/s/' + resp['shareToken']))
        if (modeEl) {
            let text = resp['shareSubfolders'] ?
                'Режим: с подпапками' : 'Режим: только эта папка'
            if (resp['shareExpired'])
                text += ' \u00b7 до ' + fmtDate(resp['shareExpired'])
            else
                text += ' \u00b7 без ограничения срока'
            modeEl.textContent = text
        }
        if (box)
            box.style.display = 'block'
    }

    // 20.2.2, 20.1.3: close the access by link
    async onFolderShareClose() {
        if (!this.sharePath)
            return
        const path = this.sharePath
        if (!confirm('Закрыть доступ по ссылке?\n\n'
                     + 'Ссылка перестанет работать'))
            return
        this.errorShow('')
        try {
            await this.ui.requestPost('/api/folder/share', {
                'path': path, 'enable': false})
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            this.errorShow(err.message || err)
            return
        }
        this.sharePath = null
        await this.ui.render()
    }

    uiEventHandler(evType, evData={}) {
        switch (evType) {
        case 'archiveDelete':
            return this.onArchiveDelete(evData)
        case 'photoMore':
            return this.loadMore()
        case 'folderCreate':
            return this.onFolderCreate()
        case 'folderColumns':
            return this.onFolderColumns(evData)
        case 'folderDelete':
            return this.onFolderDelete()
        case 'downloadPhotos':
            return this.onDownloadPhotos()
        case 'downloadVideos':
            return this.onDownloadVideos()
        case 'folderShare':
            return this.onFolderShare(evData)
        case 'folderShareClose':
            return this.onFolderShareClose()
        case 'viewAll':
            return this.onViewAll()
        }
    }

    eventHandler(type, data) {}
}
