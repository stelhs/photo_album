import { ModuleBase } from './ModuleBase.js'
import { Ui } from './Ui.js'
import { lightboxOpen, registerViewerUi } from './PhotoViewer.js'


export class ModAlbumTree extends ModuleBase {
    constructor(ui) {
        super(ui, 'album_tree', 'Альбомы')
        this.path = ''
        this.folder = null
        this.uploading = false
        this.lightbox = null
    }

    async html(args) {
        this.stopLightbox()
        this.uploading = false
        this.path = args['path'] || ''
        const resp = await this.ui.requestGet('/api/folder',
                                              {'path': this.path})
        const folder = resp['folder']
        this.folder = folder
        this.path = folder['path'] || ''

        const folders = folder['folders'] || []
        const photos = folder['photos'] || []

        const tpl = this.ui.tplOpen('mod_album_tree.html')
        tpl.assign(null, {'breadcrumbs_html': this.breadcrumbsHtml(folder)})

        if (folder['canUpload'])
            tpl.assign('upload_btn')
        if (folder['canCreate'])
            tpl.assign('create_btn')
        if (this.path && folder['canModify']) {
            tpl.assign('delete_btn')
            tpl.assign('edit_btn', {
                'edit_link': escapeHtml(
                    mklink('folder', {'path': this.path, 'edit': '1'}))})
        }
        if (folder['hiddenContent'])
            tpl.assign('hidden_warning')

        if (this.path) {
            const parent = folder['parentPath']
            const parentPath = (parent === null || parent === undefined) ?
                '' : parent
            tpl.assign('parent_nav', {
                'parent_link': escapeHtml(
                    parentPath ? mklink('album_tree', {'path': parentPath}) :
                                 mklink('album_tree'))})
        }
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
        if (!folders.length && !photos.length)
            tpl.assign(this.path ? 'empty_folder' : 'empty_root')

        const result = tpl.result()
        setTimeout(() => this.initLightbox(), 0)
        return result
    }

    breadcrumbsHtml(folder) {
        let crumbs = (folder['breadcrumbs'] || []).slice()
        if (!crumbs.length || crumbs[0]['path'] !== '')
            crumbs.unshift({'name': 'Альбомы', 'path': ''})
        else
            crumbs[0] = {'name': 'Альбомы', 'path': ''}
        let html = ''
        for (let i = 0; i < crumbs.length; i++) {
            const crumb = crumbs[i]
            if (i > 0) {
                html += this.ui.tplRender('w_breadcrumbs.html',
                                          'crumb_sep')
            }
            const title = escapeHtml(crumb['name'])
            if (i == crumbs.length - 1) {
                html += this.ui.tplRender('w_breadcrumbs.html',
                                          'crumb_current',
                                          {'title': title})
            } else {
                const link = crumb['path'] ?
                    mklink('album_tree', {'path': crumb['path']}) :
                    mklink('album_tree')
                html += this.ui.tplRender('w_breadcrumbs.html',
                                          'crumb_link',
                                          {'link': escapeHtml(link),
                                           'title': title})
            }
        }
        return html
    }

    folderCardHtml(row) {
        const tpl = this.ui.tplOpen('w_folder_card.html')
        let meta = sprintf('%d фото', row['photoCount'])
        if (row['childCount']) {
            meta += sprintf(' \u00b7 %d %s', row['childCount'],
                            pluralRu(row['childCount'], 'подпапка',
                                     'подпапки', 'подпапок'))
        }
        tpl.assign(null, {
            'link': escapeHtml(
                mklink('album_tree', {'path': row['path']})),
            'title': escapeHtml(row['name']),
            'meta': escapeHtml(meta)})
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
            'width': photo['width'] ? photo['width'] : 1200,
            'height': photo['height'] ? photo['height'] : 1200,
            'name': escapeHtml(photo['name']),
            'origName': escapeHtml(photo['origName'] || ''),
            'description': escapeHtml(desc),
            'tags_text': escapeHtml(tagsText)})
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

    initLightbox() {
        this.stopLightbox()
        const grid = $$('photo_grid')
        if (!grid)
            return
        this.lightbox = lightboxOpen(
            grid, (lightbox, pswp) =>
                registerViewerUi(lightbox, pswp, this.ui))
    }

    errorShow(msg) {
        const errDiv = $$('album_tree_error')
        if (errDiv) {
            errDiv.innerHTML = msg ? escapeHtml(msg) : ''
            errDiv.className = msg ? 'error_msg visible' : 'error_msg'
        }
    }

    onUploadShow() {
        const input = $$('album_tree_upload_input')
        if (input)
            input.click()
    }

    onUploadHide() {
        const box = $$('upload_box')
        if (box)
            box.style.display = 'none'
        const err = $$('upload_error')
        if (err)
            err.className = 'error_msg'
        const input = $$('album_tree_upload_input')
        if (input)
            input.value = ''
    }

    async goFolder(path) {
        const link = mklink('folder', {'path': path})
        if (window.location.hash == link)
            await this.ui.render()
        else
            window.location.hash = link
    }

    async onFilesSelected() {
        const input = $$('album_tree_upload_input')
        if (!input || !input.files || !input.files.length)
            return
        if (this.uploading)
            return
        const files = []
        for (let i = 0; i < input.files.length; i++)
            files.push(input.files[i])
        input.value = ''

        this.errorShow('')
        const box = $$('upload_box')
        const progressOuter = $$('upload_progress_outer')
        const progressInner = $$('upload_progress_inner')
        const statusDiv = $$('upload_status')
        const errDiv = $$('upload_error')
        if (errDiv) {
            errDiv.className = 'error_msg'
            errDiv.innerHTML = ''
        }
        if (box) {
            box.style.display = 'block'
            box.scrollIntoView({behavior: 'smooth'})
        }
        if (progressOuter)
            progressOuter.className = 'progress_outer visible'
        if (progressInner)
            progressInner.style.width = '0%'
        if (statusDiv)
            statusDiv.innerHTML = 'Загрузка...'
        this.uploading = true

        let targetPath = null
        let uploaded = 0
        let failure = null
        try {
            for (let i = 0; i < files.length; i++) {
                const file = files[i]
                if (statusDiv)
                    statusDiv.innerHTML = sprintf(
                        'Загрузка %d из %d: %s', i + 1, files.length,
                        escapeHtml(file.name))
                let url
                if (targetPath === null) {
                    url = '/api/folder/photo?createDateFolder=1' +
                          '&parentPath=' +
                          encodeURIComponent(this.path) +
                          '&name=' + encodeURIComponent(file.name)
                } else {
                    url = '/api/folder/photo?path=' +
                          encodeURIComponent(targetPath) +
                          '&name=' + encodeURIComponent(file.name)
                }
                try {
                    const resp = await this.ui.uploadPhoto(
                        url, file, (fraction) => {
                            const total = ((i + fraction) / files.length) * 100
                            if (progressInner)
                                progressInner.style.width =
                                    total.toFixed(1) + '%'
                        })
                    if (targetPath === null)
                        targetPath = resp['path']
                } catch (err) {
                    if (err instanceof Ui.AuthError)
                        throw err
                    failure = sprintf('Файл %s: %s', file.name,
                                      err.message || err)
                    break
                }
                uploaded++
            }
        } catch (err) {
            this.uploading = false
            throw err
        }
        this.uploading = false

        if (failure) {
            const msg = sprintf(
                'Ошибка загрузки (загружено %d из %d): %s',
                uploaded, files.length, failure)
            if (uploaded > 0 && targetPath !== null) {
                this.errorShow(msg)
                alert(msg)
                await this.goFolder(targetPath)
                return
            }
            if (errDiv) {
                errDiv.innerHTML = escapeHtml(msg)
                errDiv.className = 'error_msg visible'
            }
            if (statusDiv)
                statusDiv.innerHTML = ''
            return
        }
        if (progressInner)
            progressInner.style.width = '100%'
        if (statusDiv)
            statusDiv.innerHTML = sprintf('Загружено: %d', uploaded)
        if (targetPath !== null)
            await this.goFolder(targetPath)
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

    uiEventHandler(evType, evData={}) {
        switch (evType) {
        case 'uploadShow':
            return this.onUploadShow()
        case 'uploadHide':
            return this.onUploadHide()
        case 'filesSelected':
            return this.onFilesSelected()
        case 'folderCreate':
            return this.onFolderCreate()
        case 'folderDelete':
            return this.onFolderDelete()
        }
    }

    eventHandler(type, data) {}
}
