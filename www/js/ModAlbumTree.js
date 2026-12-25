import { ModuleBase } from './ModuleBase.js'
import { Ui } from './Ui.js'
import { lightboxOpen, registerViewerUi } from './PhotoViewer.js'
import { bindVideoTiles, videoItemsFromRows, videoTileHtml }
    from './PhotoViewer_Video.js'
import { ArchiveBox, assignArchiveButtons, buildingArchive }
    from './Archives_UI.js'


/**
 * Page of the albums tree (#album_tree): the list of the root and the
 *  subfolders, creation of a folder, the share link of a folder.
 *  A UI module of the SPA: extends ModuleBase, refreshed by polling.
 */
export class ModAlbumTree extends ModuleBase {
    constructor(ui) {
        super(ui, 'album_tree', 'Альбомы')
        this.path = ''
        this.folder = null
        this.lightbox = null
        this.videoBinder = null
        this.archiveBox = null
        this.sharePath = null
        this.archives = {'photos': null, 'videos': null}
    }

    async html(args) {
        this.stopLightbox()
        this.stopVideos()
        this.path = args['path'] || ''
        const resp = await this.ui.requestGet('/api/folder',
                                              {'path': this.path})
        const folder = resp['folder']
        this.folder = folder
        this.path = folder['path'] || ''

        const folders = folder['folders'] || []
        const photos = folder['photos'] || []
        const videos = folder['videos'] || []

        const tpl = this.ui.tplOpen('mod_album_tree.html')
        tpl.assign(null, {'breadcrumbs_html':
            breadcrumbsHtml(this.ui, folder)})

        if (folder['canCreate'])
            tpl.assign('create_btn')
        // 20.3: a link lives a limited time (shareLifetime). A revoked
        // or expired link is not shown - the "Share" button appears
        // again instead (it will create a new link)
        const shareActive = !!folder['shareToken'] &&
            !!folder['shareActive']
        if (this.path && folder['canModify']) {
            tpl.assign('delete_btn')
            tpl.assign('edit_btn', {
                'edit_link': escapeHtml(
                    mklink('folder', {'path': this.path, 'edit': '1'}))})
            if (!shareActive &&
                    folder['privacy'] != 'superPrivate')
                tpl.assign('share_btn')
        }
        if (folder['hiddenContent'])
            tpl.assign('hidden_warning')
        tpl.assign('share_box')

        // 14.2.4: folder archives - "Pack" or a ready archive frame
        const archives = await this.loadArchives()
        this.archives = assignArchiveButtons(
            tpl, archives, this.path,
            {'photos': folder['photoCount'] || 0,
             'videos': folder['videoCount'] || 0})
        if (folders.length) {
            tpl.assign('folders_section')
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

        const result = tpl.result()
        const shareMaxSize =
            (this.ui.config || {})['videoShareMaxSize'] || 0
        const inProgress = buildingArchive(archives, this.path)
        setTimeout(() => {
            this.initLightbox()
            this.initVideos(videos, shareMaxSize)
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
                tpl.assign('tag', {'title': escapeHtml(tag)})
        }
        return tpl.result()
    }

    photoTileHtml(photo) {
        const tpl = this.ui.tplOpen('w_photo_tile.html')
        const desc = photo['description'] ? photo['description'] : ''
        const tagsText = (photo['tags'] || []).map(t => '#' + t).join(' ')
        tpl.assign(null, {
            'url': escapeHtml(photo['url']),
            'thumb': escapeHtml(photo['thumb']),
            'width': photo['width'] ? photo['width'] : 0,
            'height': photo['height'] ? photo['height'] : 0,
            'name': escapeHtml(photo['name']),
            'origName': escapeHtml(photo['origName'] || ''),
            'description': escapeHtml(desc),
            'tags_text': escapeHtml(tagsText),
            'meta': photo['hasMeta'] ? '1' : '',
            'date': escapeHtml(photo['dateTaken'] || ''),
            'camera': escapeHtml(photo['cameraModel'] ||
                                 photo['cameraMake'] || '')})
        if (desc)
            tpl.assign('description', {'description': escapeHtml(desc)})
        if (tagsText) {
            tpl.assign('tags',
                       {'tags_text': escapeHtml(tagsText)})
        }
        return tpl.result()
    }

    stopLightbox() {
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

    initLightbox() {
        this.stopLightbox()
        const grid = $$('photo_grid')
        if (!grid)
            return
        this.lightbox = lightboxOpen(
            grid, (lightbox, pswp) =>
                registerViewerUi(lightbox, pswp, this.ui))
    }

    initVideos(videos, shareMaxSize) {
        const grid = $$('video_grid')
        if (!grid || !videos.length)
            return
        this.videoBinder = bindVideoTiles(
            grid, videoItemsFromRows(videos), this.ui,
            {'shareMaxSize': shareMaxSize})
    }

    errorShow(msg) {
        const errDiv = $$('album_tree_error')
        if (errDiv) {
            errDiv.innerHTML = msg ? escapeHtml(msg) : ''
            errDiv.className = msg ? 'error_msg visible' : 'error_msg'
        }
    }

    // 14.2.4: archives of the current folder (one photo and one video)
    async loadArchives() {
        try {
            const resp = await this.ui.requestGet('/api/archives')
            return resp['archives'] || []
        } catch (err) {
            return []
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
            linkEl.textContent = window.location.origin +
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
        case 'folderCreate':
            return this.onFolderCreate()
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
        }
    }

    eventHandler(type, data) {}
}
