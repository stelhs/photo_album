import { ModuleBase } from './ModuleBase.js'
import { Ui } from './Ui.js'
import { assignTileCaption, cameraLabel } from './Caption.js'
import { FolderPicker } from './FolderPicker.js'
import { applyViewerMeta, lightboxOpen, mediaHashOfUrl, previewSizeText,
         priorityUrl, registerViewerUi } from './PhotoViewer.js'
import { captionMetaText } from './Caption.js'
import { layerClose, layerPush } from './NavLayers.js'
import { bindVideoTiles, videoItemsFromRows, videoTileHtml,
         openVideoViewer, fmtDuration } from './PhotoViewer_Video.js'
import { ArchiveBox, assignArchiveButtons, buildingArchive }
    from './Archives_UI.js'
import { tagsHtml, tagLink, TagsSuggest } from './Tags.js'
import { ThumbQueue } from './ThumbQueue.js'


/**
 * Album page (#folder?path=...): the media tiles, the subfolders, the
 *  toolbar (upload, archive, share, delete) and the edit mode with
 *  the description, tags and privacy of the album.
 */
export class ModFolder extends ModuleBase {
    static UploadError = class extends ModuleBase.Error {}
    // 21.3: the rows of a long folder come in portions of PAGE rows
    static PAGE = 100

    constructor(ui) {
        super(ui, 'folder', 'Папка')
        this.picker = new FolderPicker(ui)
        this.folder = null
        this.path = ''
        this.editMode = false
        this.selected = new Set()
        this.pathPick = ''
        this.pathPickDisplay = '/'
        this.lightbox = null
        this.videoBinder = null
        this.archiveBox = null
        // 11.8: the page the folder edit was opened from ("album_tree"
        // for the "Альбомы" section): after saving or cancelling the
        // user comes back to that very page
        this.fromAlbumTree = false
        // 21.7: the slide to open after the page is drawn again (the
        // viewer after a photo was deleted)
        this.pendingOpenIndex = null
        this.archives = {'photos': null, 'videos': null}
        // 21.3: how many rows of the folder are in the DOM now
        this.photoOffset = 0
        this.videoOffset = 0
        this.photosTotal = 0
        this.videosTotal = 0
        this.loadingMore = false
        this.moreObserver = null
        // 11.7: the big photo of the edit mode (null when it is closed)
        this.editViewer = null
        // 11.24: the listener of the window size for the row ticks
        this.rowCheckResize = null
        // the overlay is closed when the page is left or Escape is hit
        window.addEventListener('hashchange', () => this.closeEditViewer())
        document.addEventListener('keydown', (e) => {
            if (e.key == 'Escape')
                this.closeEditViewer()
        })
    }

    async html(args) {
        // 11.7: a new page of the folder closes the big photo
        this.closeEditViewer(false)
        this.path = args['path'] || ''
        if (!this.path) {
            this.stopLightbox()
            this.stopVideos()
            const tpl = this.ui.tplOpen('mod_folder.html')
            tpl.assign(null)
            tpl.assign('no_folder')
            return tpl.result()
        }
        this.editMode = false
        this.selected = new Set()
        this.fromAlbumTree = args['from'] == 'album_tree'
        this.stopVideos()
        this.stopMore()

        // todo5 2.4: the edit page gets every row (its photo card looks
        // up a row by hash), the view page gets the first portion
        const wantEdit = args['edit'] == '1'
        const resp = await this.ui.requestGet('/api/folder', {
            'path': this.path, 'offset': 0,
            'limit': wantEdit ? 0 : ModFolder.PAGE})
        const folder = resp['folder']
        this.folder = folder
        this.editMode = wantEdit && !!folder['canModify']
        this.photosTotal = folder['photosTotal'] || 0
        this.videosTotal = folder['videosTotal'] || 0
        this.pathPick = folder['parentPath'] || ''
        const displayNames = (folder['displayPath'] || '').split(' / ')
        if (!folder['parentPath'])
            this.pathPickDisplay = '/'
        else
            this.pathPickDisplay =
                '/' + displayNames.slice(0, -1).join(' / ')

        const tpl = this.ui.tplOpen('mod_folder.html')
        const editLink = mklink('folder', {'path': this.path, 'edit': '1'})
        const cancelLink = this.cancelLink(folder['path'] || this.path)

        const meta = this.folderMeta(folder)

        tpl.assign(null)
        tpl.assign('page_body', {
            'name': escapeHtml(folder['name']),
            'breadcrumbs_html': breadcrumbsHtml(this.ui, folder),
            'meta': escapeHtml(meta)})

        if (!this.editMode && folder['canModify']) {
            tpl.assign('edit_btn', {'edit_link': escapeHtml(editLink)})
            // 20.3: an expired link can be enabled again - the "Share"
            // button is shown while there is no active link
            if (!folder['shareActive'] &&
                    folder['privacy'] != 'superPrivate')
                tpl.assign('share_create')
        }
        // The "Add media" button is right of "Back" and only in the folder
        // edit mode (the view mode has "+Media" in the top bar)
        if (this.editMode && folder['canUpload'])
            tpl.assign('upload_btn')
        if (folder['description']) {
            tpl.assign('description',
                       {'description': escapeHtml(folder['description'])})
        }
        const tags = folder['tags'] || []
        if (tags.length) {
            tpl.assign('tags')
            for (let tag of tags)
                tpl.assign('tag', {'title': escapeHtml(tag),
                                   'link': escapeHtml(tagLink(tag))})
        }
        const privacy = folder['privacy']
        if (privacy && privacy != 'public') {
            tpl.assign('privacy_badge', {
                'privacy': escapeHtml(privacy),
                'privacy_title': escapeHtml(privacyLabel(privacy))})
        }
        if (folder['hiddenContent'])
            tpl.assign('hidden_warning')

        if (folder['shareToken'])
            this.assignShareBox(tpl, folder)

        if (this.editMode) {
            tpl.assign('edit_box', {
                'name': escapeHtml(folder['name']),
                'description': escapeHtml(folder['description'] || ''),
                'tags_text': escapeHtml(tags.join(', ')),
                'parent_display': escapeHtml(this.pathPickDisplay),
                'cancel_link': escapeHtml(cancelLink)})
            if (folder['isAdmin']) {
                tpl.assign('privacy_field')
                for (let value of PRIVACY_VALUES) {
                    tpl.assign('option', {
                        'value': escapeHtml(value),
                        'selected': value == folder['privacy'] ?
                            ' selected' : '',
                        'title': escapeHtml(privacyLabel(value))})
                }
            }
        }

        // 14.2.4: folder archives - "Pack" or a ready archive frame.
        // 21.3: the rows come with the folder JSON (no second request on
        // the way of the navigation)
        const archives = this.folderArchives(folder)
        this.archives = assignArchiveButtons(
            tpl, archives, this.path,
            {'photos': folder['photoCount'] || 0,
             'videos': folder['videoCount'] || 0})
        const inProgress = buildingArchive(archives, this.path)

        const children = folder['folders'] || []
        if (children.length) {
            tpl.assign('folders_section')
            // 11.24: the tile "Смотреть всё" of the subfolder photos is
            // the first one and apart from the rest: its own row above
            // the tiles (with a gap and a separating line)
            if (folder['allPhotosCount'] > 0)
                tpl.assign('folder_all_section',
                           {'html': this.allTileHtml(folder)})
            for (let row of children)
                tpl.assign('folder_tile',
                           {'html': this.folderTileHtml(row)})
        }

        if (this.editMode) {
            tpl.assign('selection_toolbar')
        }

        const photos = folder['photos'] || []
        const videos = folder['videos'] || []
        if (photos.length) {
            if (this.editMode) {
                tpl.assign('photo_edit_grid')
                for (let photo of photos) {
                    tpl.assign('photo_edit_row',
                               {'html': this.photoEditTileHtml(photo)})
                }
            } else {
                tpl.assign('photo_grid')
                for (let photo of photos) {
                    tpl.assign('photo_row',
                               {'html': this.photoTileHtml(photo)})
                }
            }
        }
        if (videos.length) {
            if (this.editMode) {
                tpl.assign('video_edit_grid')
                for (let video of videos) {
                    tpl.assign('video_edit_row',
                               {'html': this.videoEditTileHtml(video)})
                }
            } else {
                tpl.assign('video_grid')
                for (let video of videos) {
                    tpl.assign('video_row',
                               {'html': videoTileHtml(this.ui, video)})
                }
            }
        }
        if (!photos.length && !videos.length)
            tpl.assign('no_photos')

        this.photoOffset = photos.length
        this.videoOffset = videos.length
        if (!this.editMode && this.hasMore())
            tpl.assign('more_btn')

        const result = tpl.result()
        const openPhotoHash = args['photo'] || null
        const openVideoHash = args['video'] || null
        const openIndex = this.pendingOpenIndex
        this.pendingOpenIndex = null
        const shareMaxSize =
            (this.ui.config || {})['videoShareMaxSize'] || 0
        const editMode = this.editMode
        setTimeout(() => {
            if (!editMode) {
                this.initLightbox(openPhotoHash, openIndex)
                this.initVideos(videos, openVideoHash, shareMaxSize)
                this.watchMore()
            } else {
                // 11.24: the tick of a whole row of the photo grid
                this.attachRowChecks()
            }
            if (inProgress) {
                const boxEl = $$('archive_status')
                if (boxEl)
                    this.attachArchive(boxEl, inProgress)
            }
            // 15.5: the existing tags under the tag field of the folder
            // edit form (the choice and the autocompletion)
            new TagsSuggest(this.ui, 'edit_folder_tags',
                            'edit_folder_tags_hint')
        }, 0)
        return result
    }

    // 11.8: where "Отмена" and the save go: back to the page the edit
    // was opened from (the "Альбомы" section or the folder page)
    cancelLink(path=null) {
        const slug = path || this.path
        if (this.fromAlbumTree)
            return mklink('album_tree', {'path': slug})
        return mklink('folder', {'path': slug})
    }

    assignShareBox(tpl, folder) {
        const mode = (folder['shareSubfolders'] === false) ?
            'Режим: только эта папка' : 'Режим: с подпапками'
        tpl.assign('share_box', {
            'share_link': escapeHtml(siteOrigin() + '/s/' +
                                     folder['shareToken']),
            'share_mode': escapeHtml(mode)})
        if (folder['shareActive'] && !folder['shareExpired']) {
            tpl.assign('share_unlimited')
        } else if (folder['shareExpired']) {
            let text = 'Действует до: ' + fmtDate(folder['shareExpired'])
            if (!folder['shareActive'])
                text += ' (срок истёк)'
            tpl.assign('share_expired',
                       {'share_expired_text': escapeHtml(text)})
        } else if (!folder['shareActive']) {
            tpl.assign('share_inactive')
        }
        if (folder['canModify'])
            tpl.assign('share_close')
    }

    // 9.1.5: the counters of a folder: "N photos · M videos ·
    // K subfolders" (the same line in the header and in the tiles)
    folderMeta(row) {
        let meta = sprintf('%d фото', row['photoCount'] || 0)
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

    folderTileHtml(row) {
        const tpl = this.ui.tplOpen('w_folder_tile.html')
        tpl.assign(null, {
            'link': escapeHtml(
                mklink('album_tree', {'path': row['path']})),
            'title': escapeHtml(row['name']),
            'meta': escapeHtml(this.folderMeta(row))})
        if (row['cover'])
            tpl.assign('cover_img', {'cover': escapeHtml(row['cover'])})
        else
            tpl.assign('no_cover')
        return tpl.result()
    }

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
            // 11.13: the direct address of the file (its blob name)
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
        // 11.2: the caption under the photo: the date of the shot, the
        // camera and who added the file
        assignTileCaption(tpl, photo)
        return tpl.result()
    }

    photoEditTileHtml(photo) {
        const desc = photo['description'] ? photo['description'] : ''
        const tagsText = (photo['tags'] || []).map(t => '#' + t).join(' ')
        const tpl = this.ui.tplOpen('w_photo_edit_tile.html')
        tpl.assign(null, {
            'name': escapeHtml(photo['name']),
            'thumb': escapeHtml(photo['thumb']),
            'hash': escapeHtml(photo['hash']),
            'preview': escapeHtml(photo['preview'] || photo['url'] || ''),
            'original': escapeHtml(photo['url'] || ''),
            'description': escapeHtml(desc),
            'tags_text': escapeHtml(tagsText),
            'tags_html': tagsHtml(photo['tags'] || [])})
        if (desc)
            tpl.assign('description', {'description': escapeHtml(desc)})
        if (tagsText)
            tpl.assign('tags',
                       {'tags_text': escapeHtml(tagsText),
                        'tags_html': tagsHtml(photo['tags'] || [])})
        return tpl.result()
    }

    // Video tile in edit mode (9.2.2): file details
    videoEditTileHtml(video) {
        const desc = video['description'] ? video['description'] : ''
        const tagsText = (video['tags'] || []).map(t => '#' + t).join(' ')
        const meta = []
        if (video['duration'])
            meta.push('длительность ' + fmtDuration(video['duration']))
        meta.push('размер ' + formatSize(video['size'] || 0))
        if (video['width'] && video['height'])
            meta.push(video['width'] + 'x' + video['height'])
        const tpl = this.ui.tplOpen('w_video_edit_tile.html')
        tpl.assign(null, {
            'name': escapeHtml(video['name']),
            'hash': escapeHtml(video['hash']),
            'meta_text': escapeHtml(meta.join(' \u00b7 ')),
            'description': escapeHtml(desc),
            'tags_text': escapeHtml(tagsText),
            'tags_html': tagsHtml(video['tags'] || [])})
        if (video['poster'])
            tpl.assign('poster_img',
                       {'poster_url': escapeHtml(video['poster'])})
        else
            tpl.assign('poster_placeholder')
        if (desc)
            tpl.assign('description', {'description': escapeHtml(desc)})
        if (tagsText)
            tpl.assign('tags',
                       {'tags_text': escapeHtml(tagsText),
                        'tags_html': tagsHtml(video['tags'] || [])})
        return tpl.result()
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

    // Video tiles and clicks on them (section 10)
    initVideos(videos, openVideoHash=null, shareMaxSize=0) {
        this.stopVideos()
        const grid = $$('video_grid')
        if (!grid || !videos.length)
            return
        // 11.12: the address of the site page needs the folder of the page
        const items = videoItemsFromRows(videos, this.path || '')
        this.videoBinder = bindVideoTiles(grid, items, this.ui,
                                          {'shareMaxSize': shareMaxSize})
        if (openVideoHash) {
            const index = items.findIndex(v => v['hash'] == openVideoHash)
            if (index >= 0)
                openVideoViewer(items, index, this.ui,
                                {'shareMaxSize': shareMaxSize})
        }
    }

    // 14.2.4: archives of the current folder (one photo and one video).
    // 21.3: they come inside the folder JSON: the page does not make a
    // second request before it is drawn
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
        if (this.loadingMore || !this.folder || this.editMode)
            return
        if (!this.hasMore())
            return
        this.loadingMore = true
        const offset = Math.min(this.photoOffset, this.videoOffset)
        try {
            const resp = await this.ui.requestGet('/api/folder', {
                'path': this.path, 'offset': offset,
                'limit': ModFolder.PAGE})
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
            this.selectionError(err.message || err)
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

    // 14.2: export the folder to ZIP through /api/archive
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

    // The archive is ready, cancelled or deleted - re-render the page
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
        try {
            await this.ui.requestDelete('/api/archive/' +
                                         encodeURIComponent(row['id']))
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            alert(err.message || err)
            return
        }
        this.archives[kind] = null
        await this.ui.render()
    }

    stopLightbox() {
        // 21.5: a viewer that is still loading (async) is dropped too
        this._lightboxToken = (this._lightboxToken || 0) + 1
        if (this.lightbox) {
            try { this.lightbox.destroy() } catch (err) {}
            this.lightbox = null
        }
    }

    // 21.5: the viewer and PhotoSwipe are loaded on demand (async)
    initLightbox(openPhotoHash=null, openIndex=null) {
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
            else if (openPhotoHash && this.folder) {
                const photos = this.folder['photos'] || []
                const index = photos.findIndex(
                    p => p['hash'] == openPhotoHash)
                if (index >= 0)
                    lightbox.loadAndOpen(index)
            }
        })
    }

    applySelectionDom() {
        const tiles =
            document.querySelectorAll('#photo_edit_grid .photo_tile')
        for (let tile of tiles) {
            const name = tile.dataset.name
            const on = this.selected.has(name)
            tile.classList.toggle('selected', on)
            const chk = tile.querySelector('.photo_check')
            if (chk)
                chk.textContent = on ? '\u2713' : ''
        }
        // 11.7: the same checkbox in the big photo of the edit mode
        const boxChk = $$('edit_viewer_check')
        if (boxChk && this.editViewer) {
            const on = this.selected.has(this.editViewer['name'])
            boxChk.textContent = on ? '\u2713' : ''
            boxChk.classList.toggle('selected', on)
        }
        // 11.24: the ticks of the rows show how much of each row is marked
        this.applyRowChecks()
    }

    // 11.24: the tick of a whole row of the photo grid in edit mode. The
    // grid is a flowing set of tiles (the number of the columns depends
    // on the width of the screen), so the rows are read from the layout:
    // the tiles with the same top belong to one row
    editGridRows() {
        const grid = $$('photo_edit_grid')
        if (!grid)
            return []
        const rows = []
        let row = null
        let rowTop = null
        for (let tile of grid.querySelectorAll('.photo_tile')) {
            const top = tile.offsetTop
            if (!row || Math.abs(top - rowTop) > 2) {
                row = []
                rowTop = top
                rows.push(row)
            }
            row.push(tile)
        }
        return rows
    }

    // 11.24: builds the ticks of the rows again (after the page is drawn
    // and when the window changes its width) and shows the marks of the
    // selected photos: the whole row is marked, a part of it, or nothing
    applyRowChecks() {
        const grid = $$('photo_edit_grid')
        if (!grid)
            return
        for (let old of Array.from(grid.querySelectorAll('.row_check')))
            old.remove()
        for (let row of this.editGridRows()) {
            const names = row.map(tile => tile.dataset.name)
            let top = Infinity
            let bottom = -Infinity
            let marked = 0
            for (let tile of row) {
                top = Math.min(top, tile.offsetTop)
                bottom = Math.max(bottom,
                                  tile.offsetTop + tile.offsetHeight)
                if (this.selected.has(tile.dataset.name))
                    marked += 1
            }
            const whole = marked > 0 && marked === row.length
            const tick = document.createElement('span')
            tick.className = 'row_check'
            if (whole)
                tick.classList.add('row_check_all')
            else if (marked > 0)
                tick.classList.add('row_check_part')
            tick.textContent = whole ? '\u2713' :
                (marked > 0 ? '\u2013' : '')
            tick.title = whole ? 'Снять отметку с ряда' :
                'Отметить весь ряд'
            tick.style.top = Math.round(top + (bottom - top - 26) / 2) +
                'px'
            tick.addEventListener('click', (e) => {
                e.preventDefault()
                e.stopPropagation()
                this.onRowSelect(names)
            })
            grid.appendChild(tick)
        }
    }

    // 11.24: a click on the tick of a row marks the whole row at once;
    // when the whole row is marked already, the click unmarks it
    onRowSelect(names) {
        if (!names || !names.length)
            return
        const whole = names.every(name => this.selected.has(name))
        for (let name of names) {
            if (whole)
                this.selected.delete(name)
            else
                this.selected.add(name)
        }
        this.selectionError('')
        this.applySelectionDom()
    }

    // 11.24: the rows depend on the width of the screen, so the ticks
    // are built again when the window changes its size
    attachRowChecks() {
        this.applyRowChecks()
        if (this.rowCheckResize)
            return
        this.rowCheckResize = () => {
            if ($$('photo_edit_grid'))
                this.applyRowChecks()
        }
        window.addEventListener('resize', this.rowCheckResize)
    }

    // ----- 11.7: the big photo of the folder edit mode -----

    // A click on a photo tile in edit mode shows the photo larger with
    // the marks of the tile: checkbox, pencil and cross
    onPhotoView(evData) {
        const name = (evData && evData['name']) || ''
        if (!name)
            return
        let photo = null
        for (let row of (this.folder ? (this.folder['photos'] || []) : [])) {
            if (row['name'] == name) {
                photo = row
                break
            }
        }
        this.openEditViewer({
            'name': name,
            'hash': (evData && evData['hash']) || (photo && photo['hash']) ||
                '',
            'preview': (evData && evData['preview']) ||
                (photo && (photo['preview'] || photo['url'])) || '',
            'original': (evData && evData['original']) ||
                (photo && photo['url']) || '',
            'tags': (photo && photo['tags']) || [],
            'size': (photo && photo['size']) || 0,
            'dateTaken': (photo && photo['dateTaken']) || '',
            'cameraMake': (photo && photo['cameraMake']) || '',
            'cameraModel': (photo && photo['cameraModel']) || '',
            'width': (photo && photo['width']) || 0,
            'height': (photo && photo['height']) || 0})
    }

    // Builds the overlay and adds it to the document
    openEditViewer(data) {
        this.closeEditViewer(false)
        if (!data || !data['name'])
            return
        this.editViewer = data
        // 21.7: the big photo goes before the thumbnails of the tiles
        ThumbQueue.pause()
        const tpl = this.ui.tplOpen('w_edit_viewer.html')
        tpl.assign(null)
        tpl.assign('edit_viewer', {
            'name': escapeHtml(data['name']),
            'preview': escapeHtml(priorityUrl(data['preview'])),
            'tags_html': tagsHtml(data['tags'] || []),
            // 11.7: the date with the camera and the sizes of the image
            // on the screen and of the original one
            'meta_text': escapeHtml(captionMetaText(
                data['dateTaken'], data['cameraMake'], data['cameraModel'])),
            'res_text': escapeHtml(this.editViewerResText(data, false))})
        if (data['original'] && data['original'] != data['preview'])
            tpl.assign('original_btn')
        const holder = document.createElement('div')
        holder.innerHTML = tpl.result()
        const el = holder.firstElementChild
        if (!el)
            return
        document.body.appendChild(el)
        // 24.9: Back closes the big photo of the edit mode
        layerPush('editViewer', () => this.closeEditViewer(false, true))
        this.applySelectionDom()
    }

    // 21.7: resume - False when the page is being rebuilt or another
    // photo is opened at once (the tiles must not start loading)
    // fromHistory: closed by the Back button of the browser
    closeEditViewer(resume=true, fromHistory=false) {
        const wasOpen = !!this.editViewer
        this.editViewer = null
        const el = $$('edit_viewer')
        if (el && el.parentNode)
            el.parentNode.removeChild(el)
        if (wasOpen && resume)
            ThumbQueue.resume()
        if (wasOpen && !fromHistory)
            layerClose('editViewer')
    }

    // 11.7: "превью 1280×853 · оригинал 4032×2720"; when the original is
    // on the screen the line starts with it: "показано 4032×2720
    // (оригинал) · превью 1280×853"
    editViewerResText(data, originalShown) {
        const previewSize = (this.ui.config || {})['previewSize']
        const preview = previewSizeText(data, previewSize)
        const original = (Number(data['width']) && Number(data['height'])) ?
            (Number(data['width']) + '\u00d7' + Number(data['height'])) : ''
        const bytes = Number(data['size'] || 0) ?
            formatSize(data['size']) : ''
        const parts = []
        if (originalShown) {
            if (original)
                parts.push('показано ' + original + ' (оригинал)')
            if (preview)
                parts.push('превью ' + preview)
            return parts.join(' \u00b7 ')
        }
        parts.push(preview ? 'превью ' + preview : 'превью')
        if (original)
            parts.push('оригинал ' + original)
        else if (bytes)
            parts.push('оригинал ' + bytes)
        return parts.join(' \u00b7 ')
    }

    // 11.7: the "Original" chip loads the full-size photo in place
    onEditViewerOriginal() {
        const data = this.editViewer
        if (!data)
            return
        const img = $$('edit_viewer_img')
        if (img && data['original'])
            img.src = data['original']
        const chip = $$('edit_viewer_orig')
        if (chip && chip.parentNode)
            chip.parentNode.removeChild(chip)
        const res = $$('edit_viewer_res')
        if (res)
            res.textContent = this.editViewerResText(data, true)
    }

    onEditViewerSelect() {
        if (!this.editViewer)
            return
        this.onPhotoSelect({'name': this.editViewer['name']})
    }

    // 11.9: the card opens above the big photo, "Отмена" returns to it
    onEditViewerEdit() {
        const data = this.editViewer
        if (!data)
            return
        this.onPhotoMetaShow({'hash': data['hash'], 'name': data['name']})
    }

    async onEditViewerDelete() {
        const data = this.editViewer
        if (!data)
            return
        this.closeEditViewer()
        await this.onPhotoDelete({'name': data['name']})
    }

    selectionError(msg) {
        const errDiv = $$('selection_error')
        if (errDiv) {
            errDiv.innerHTML = msg ? escapeHtml(msg) : ''
            errDiv.className = msg ? 'error_msg visible' : 'error_msg'
        }
    }

    async onSave() {
        const nameInput = $$('edit_folder_name')
        const descInput = $$('edit_folder_description')
        const tagsInput = $$('edit_folder_tags')
        const errDiv = $$('edit_folder_error')
        const name = nameInput ? nameInput.value.trim() : ''
        const description = descInput ? descInput.value.trim() : ''
        const tags = tagsInput ? tagsInput.value.trim() : ''
        if (errDiv) {
            errDiv.className = 'error_msg'
            errDiv.innerHTML = ''
        }
        if (!name) {
            if (errDiv) {
                errDiv.innerHTML = 'Введите название папки'
                errDiv.className = 'error_msg visible'
            }
            return
        }
        const payload = {
            'path': this.path,
            'name': name,
            'description': description,
            'tags': tags,
            'parentPath': this.pathPick}
        const privacyEl = $$('edit_folder_privacy')
        if (privacyEl)
            payload['privacy'] = privacyEl.value
        try {
            const resp = await this.ui.requestPost('/api/folder/update',
                                                   payload)
            // 11.8: back to the page the edit was opened from (the
            // "Албомы" section or the folder page)
            const link = this.cancelLink(resp['path'])
            if (window.location.hash == link)
                await this.ui.render()
            else
                window.location.hash = link
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            if (errDiv) {
                errDiv.innerHTML = escapeHtml(err.message || err)
                errDiv.className = 'error_msg visible'
            }
        }
    }

    async onPathPick() {
        const res = await this.picker.open({
            'title': 'Выберите родительскую папку',
            'selectedPath': this.pathPick,
            'rootSelectable': true,
            'excludePaths': [this.path]})
        if (!res)
            return
        this.pathPick = res['path']
        this.pathPickDisplay = (res['displayPath'] == '/') ?
            '/' : '/' + res['displayPath']
        const el = $$('edit_folder_parent_path')
        if (el)
            el.textContent = this.pathPickDisplay
    }

    async onFolderDelete() {
        const folder = this.folder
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
        try {
            await this.deleteFolderAndGoParent(folder['hiddenContent'])
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            if (err instanceof Ui.NetworkError &&
                    err.errCode == 'confirmRequired') {
                if (!confirm('Внимание: в папке есть скрытое содержимое. ' +
                             'Удалить папку со всем содержимым?'))
                    return
                try {
                    await this.deleteFolderAndGoParent(true)
                } catch (err2) {
                    if (err2 instanceof Ui.AuthError)
                        throw err2
                    this.selectionError(err2.message || err2)
                }
                return
            }
            this.selectionError(err.message || err)
        }
    }

    async deleteFolderAndGoParent(force=false) {
        const parentPath = this.folder['parentPath'] || ''
        const payload = {'path': this.path}
        if (force)
            payload['force'] = true
        await this.ui.requestPost('/api/folder/delete', payload)
        const link = parentPath ?
            mklink('album_tree', {'path': parentPath}) :
            mklink('album_tree')
        if (window.location.hash == link)
            await this.ui.render()
        else
            window.location.hash = link
    }

    async onShareEnable() {
        const subEl = $$('share_subfolders')
        const subfolders = subEl ? !!subEl.checked : true
        try {
            const resp = await this.ui.requestPost('/api/folder/share', {
                'path': this.path, 'enable': true,
                'subfolders': subfolders})
            this.folder['shareSubfolders'] = resp['shareSubfolders']
            this.folder['shareToken'] = resp['shareToken']
            this.folder['shareExpired'] = resp['shareExpired']
            this.folder['shareActive'] = resp['shareActive']
            await this.ui.render()
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            alert(err.message || err)
        }
    }

    async onShareDisable() {
        if (!confirm('Закрыть доступ по ссылке?\n\n'
                     + 'Ссылка перестанет работать'))
            return
        try {
            await this.ui.requestPost('/api/folder/share', {
                'path': this.path, 'enable': false})
            this.folder['shareToken'] = null
            this.folder['shareExpired'] = null
            this.folder['shareActive'] = false
            await this.ui.render()
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            alert(err.message || err)
        }
    }

    onPhotoSelect(evData) {
        const name = evData['name']
        if (!name)
            return
        if (this.selected.has(name))
            this.selected.delete(name)
        else
            this.selected.add(name)
        this.selectionError('')
        this.applySelectionDom()
    }

    onSelectAll() {
        for (let photo of (this.folder['photos'] || []))
            this.selected.add(photo['name'])
        this.selectionError('')
        this.applySelectionDom()
    }

    onSelectNone() {
        this.selected.clear()
        this.selectionError('')
        this.applySelectionDom()
    }

    async onTagsSelected() {
        if (!this.selected.size) {
            this.selectionError('Сначала отметьте фотографии')
            return
        }
        const tags = prompt(
            'Теги для отмеченных фото (через запятую или пробел)')
        if (tags === null)
            return
        const hashes = []
        for (let photo of (this.folder['photos'] || [])) {
            if (this.selected.has(photo['name']))
                hashes.push(photo['hash'])
        }
        try {
            const resp = await this.ui.requestPost('/api/photos/tags',
                {'hashes': hashes, 'tags': tags})
            // 11.20: the news of the work goes to the status line of the
            // top bar, not to an alert with the OK button
            this.ui.topStatus(sprintf('Обновлено фото: %d',
                                      resp['updated'] || 0))
            await this.ui.render()
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            this.selectionError(err.message || err)
        }
    }

    async onCopySelected() {
        await this.transferSelected(false)
    }

    async onMoveSelected() {
        await this.transferSelected(true)
    }

    async transferSelected(move) {
        if (!this.selected.size) {
            this.selectionError('Сначала отметьте фотографии')
            return
        }
        const target = await this.picker.open({
            'title': move ? 'Перенести в папку...' :
                            'Скопировать в папку...',
            'selectedPath': '',
            'rootSelectable': false})
        if (!target)
            return
        const linkNames = Array.from(this.selected)
        const url = move ? '/api/folder/photos/move' :
                           '/api/folder/photos/copy'
        try {
            const resp = await this.ui.requestPost(url, {
                'path': this.path,
                'targetPath': target['path'],
                'linkNames': linkNames})
            const skipped = (resp['skipped'] || []).length
            // 11.20: the result is written to the status line of the top
            // bar (it stays 20 seconds and goes away by itself), not to
            // a browser alert with the OK button
            if (move) {
                let msg = sprintf('Перенесено объектов: %d',
                                  resp['moved'] || 0)
                if (skipped)
                    msg += sprintf('; уже были в целевой папке: %d',
                                   skipped)
                this.ui.topStatus(msg)
                if (resp['sourceEmpty']) {
                    if (confirm(sprintf(
                            'В папке «%s» не осталось ни фотографий, ' +
                            'ни подпапок. Удалить папку?',
                            this.folder['name']))) {
                        await this.deleteFolderAndGoParent()
                        return
                    }
                }
                await this.ui.render()
            } else {
                let msg = sprintf('Скопировано объектов: %d',
                                  resp['copied'] || 0)
                if (skipped)
                    msg += sprintf('; уже были в целевой папке: %d',
                                   skipped)
                this.ui.topStatus(msg)
                await this.ui.render()
            }
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            this.selectionError(err.message || err)
        }
    }

    async onPhotoDelete(evData) {
        const linkName = evData['name']
        if (!linkName)
            return
        if (!confirm(sprintf('Удалить фотографию «%s»?', linkName)))
            return
        try {
            await this.ui.requestPost('/api/folder/photo/delete', {
                'path': this.path, 'linkName': linkName})
            this.selected.delete(linkName)
            await this.ui.render()
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            this.selectionError(err.message || err)
        }
    }

    // The pencil on a tile in edit mode opens the separate photo
    // edit section
    // 11.9: the pencil of a tile opens the modal card of the photo
    onPhotoMetaShow(evData) {
        const hash = evData['hash'] || ''
        if (!hash)
            return
        const photo = this.photoRowByHash(hash)
        this.ui.photoCard.open({
            'hash': hash,
            'name': (photo && photo['name']) || evData['name'] || '',
            'preview': ((photo && photo['preview']) || '') ||
                ('/api/media/' + encodeURIComponent(hash) +
                 '?size=preview&priority=1'),
            'description': (photo && photo['description']) || '',
            'tags': (photo && photo['tags']) || []},
            (saved) => this.onPhotoCardSaved(saved),
            {'path': this.path,
             'linkName': (photo && photo['name']) || evData['name'] || ''},
            (oldHash, resp) => this.onPhotoCardRotated(oldHash, resp))
    }

    // 11.23: the photo was turned in the card of the edit mode: the page
    // is built again with the new blob of the photo (the card lives in
    // the body, it stays on top) and the big photo of the edit mode, if
    // it shows that very file, takes the turned picture
    async onPhotoCardRotated(oldHash, resp) {
        this.applyPhotoRotated(oldHash, resp)
        if (this.editViewer && this.editViewer['hash'] == oldHash) {
            this.editViewer['hash'] = resp['hash']
            if (resp['preview'])
                this.editViewer['preview'] = resp['preview']
            if (resp['url'])
                this.editViewer['original'] = resp['url']
            if (resp['width'])
                this.editViewer['width'] = resp['width']
            if (resp['height'])
                this.editViewer['height'] = resp['height']
            const img = $$('edit_viewer_img')
            if (img && resp['preview'])
                img.src = priorityUrl(resp['preview'])
            const res = $$('edit_viewer_res')
            if (res)
                res.textContent = this.editViewerResText(this.editViewer,
                                                         false)
        }
        await this.ui.render()
    }

    // 11.9: the photo card of a tile was saved: the page shows the new
    // description and tags (the edit mode stays)
    async onPhotoCardSaved(saved) {
        this.applyPhotoMeta(saved['hash'], {
            'caption': saved['description'] || '',
            'tags': saved['tags'] || []})
        await this.ui.render()
    }

    photoRowByHash(hash) {
        for (let row of (this.folder ? (this.folder['photos'] || []) : [])) {
            if (row['hash'] == hash)
                return row
        }
        return null
    }

    // 11.8: delete the marked photos and videos of the folder (there are
    // no crosses on the tiles any more)
    async onDeleteSelected() {
        if (!this.selected.size) {
            this.selectionError('Сначала отметьте фотографии')
            return
        }
        const names = Array.from(this.selected)
        let msg = sprintf('Удалить отмеченные файлы: %d?', names.length)
        if (!confirm(msg))
            return
        let failed = 0
        for (let name of names) {
            try {
                await this.ui.requestPost('/api/folder/photo/delete', {
                    'path': this.path, 'linkName': name})
                this.selected.delete(name)
            } catch (err) {
                if (err instanceof Ui.AuthError)
                    throw err
                failed++
                this.selectionError(err.message || err)
            }
        }
        if (failed)
            alert(sprintf('Не удалось удалить файлов: %d', failed))
        await this.ui.render()
    }

    uiEventHandler(evType, evData={}) {
        switch (evType) {
        case 'viewAll':
            return this.onViewAll()
        case 'archiveDelete':
            return this.onArchiveDelete(evData)
        case 'photoMore':
            return this.loadMore()
        case 'save':
            return this.onSave()
        case 'pathPick':
            return this.onPathPick()
        case 'folderDelete':
            return this.onFolderDelete()
        case 'shareEnable':
            return this.onShareEnable()
        case 'shareDisable':
            return this.onShareDisable()
        case 'downloadPhotos':
            return this.onDownloadPhotos()
        case 'downloadVideos':
            return this.onDownloadVideos()
        case 'photoSelect':
            return this.onPhotoSelect(evData)
        case 'photoView':
            return this.onPhotoView(evData)
        case 'editViewerClose':
            return this.closeEditViewer()
        case 'editViewerSelect':
            return this.onEditViewerSelect()
        case 'editViewerEdit':
            return this.onEditViewerEdit()
        case 'editViewerDelete':
            return this.onEditViewerDelete()
        case 'editViewerOriginal':
            return this.onEditViewerOriginal()
        case 'selectAll':
            return this.onSelectAll()
        case 'selectNone':
            return this.onSelectNone()
        case 'tagsSelected':
            return this.onTagsSelected()
        case 'copySelected':
            return this.onCopySelected()
        case 'moveSelected':
            return this.onMoveSelected()
        case 'photoDelete':
            return this.onPhotoDelete(evData)
        case 'photoMetaShow':
            return this.onPhotoMetaShow(evData)
        case 'deleteSelected':
            return this.onDeleteSelected()
        }
    }

    eventHandler(type, data) {}
}
