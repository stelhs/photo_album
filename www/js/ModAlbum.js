import { ModuleBase } from './ModuleBase.js'
import { Ui } from './Ui.js'
import { lightboxOpen, registerViewerUi } from './PhotoViewer.js'


export class ModAlbum extends ModuleBase {
    static UploadError = class extends ModuleBase.Error {}

    constructor(ui) {
        super(ui, 'album');
        this.album = null
        this.selectedFiles = []
        this.uploading = false
        this.uploadVisible = false
        this.editVisible = false
        this.lightbox = null
        this.photoEditId = null
        this.openPhotoId = null
    }

    async html(args) {
        const albumId = args['id']
        if (args['edit'] == '1')
            this.editVisible = true
        this.openPhotoId = args['photo'] ? args['photo'] : null
        this.photoEditId = null
        this.album = await this.albumGet(albumId)

        const album = this.album
        const tagsHtml = album.tags.length ?
            '<div class="tags">' + album.tags.map(t =>
                '<span class="tag">' + escapeHtml(t) + '</span>').join('') + '</div>' : ''

        const tpl = this.ui.tplOpen('mod_album.html')
        tpl.assign(null, {'title': escapeHtml(album.title),
                          'description': escapeHtml(album.description),
                          'tags_html': tagsHtml,
                          'photo_count': album.photoCount,
                          'created': fmtDate(album.created),
                          'updated': fmtDate(album.updated)})

        if (album.shareToken)
            tpl.assign('share_box', {'link': escapeHtml(window.location.origin + '/s/' + album.shareToken)})

        if (this.editVisible)
            tpl.assign('edit_box', {'title': escapeHtml(album.title),
                                    'description': escapeHtml(album.description),
                                    'tags_text': escapeHtml(album.tags.join(', '))})

        tpl.assign('upload_box', {'upload_description': escapeHtml(album.description)})

        if (album.photos && album.photos.length) {
            tpl.assign('photo_grid')
            for (let photo of album.photos) {
                const desc = photo.description ? photo.description : ''
                const row = {'id': photo.id,
                             'url': photo.url,
                             'thumb': photo.thumb,
                             'name': escapeHtml(photo.name),
                             'description': escapeHtml(desc),
                             'description_html': desc ?
                                 '<div class="photo_desc">' + escapeHtml(desc) + '</div>' : '',
                             'width': photo.width ? photo.width : 1200,
                             'height': photo.height ? photo.height : 1200}
                tpl.assign('photo_row', row)
            }
        } else {
            tpl.assign('no_photos')
        }
            // edit_box uses album fields, already assigned above

        const result = tpl.result()
        const albumIdForLightbox = album.id
        const openPhotoId = this.openPhotoId
        setTimeout(() => {
            this.initLightbox(albumIdForLightbox, openPhotoId)
            const box = $$('upload_box')
            if (box)
                box.style.display = this.uploadVisible ? 'block' : 'none'
        }, 0)
        return result
    }

    async albumGet(albumId) {
        const resp = await this.ui.requestGet('/api/album/' + encodeURIComponent(albumId))
        return resp['album']
    }

    initLightbox(albumId, openPhotoId=null) {
        if (this.lightbox) {
            try { this.lightbox.destroy() } catch (err) {}
            this.lightbox = null
        }
        this.lightbox = lightboxOpen($$('photo_grid'), registerViewerUi)
        // открыть просмотрщик сразу на конкретной фотографии (переход из
        // результатов поиска)
        if (openPhotoId && this.lightbox && this.album) {
            const index = this.album.photos.findIndex(p => p.id == openPhotoId)
            if (index >= 0)
                this.lightbox.loadAndOpen(index)
        }
    }

    currentAlbumId() {
        const [module, args] = this.ui.urlParse()
        return args['id']
    }

    async onUploadStart() {
        if (this.uploading)
            return
        if (!this.selectedFiles.length) {
            this.errorShow('Сначала выберите файлы')
            return
        }
        const albumId = this.currentAlbumId()
        const album = this.album
        const descInput = $$('upload_description')
        const description = descInput ? descInput.value.trim() : ''
        const errDiv = $$('upload_error')
        const statusDiv = $$('upload_status')
        const progressOuter = $$('upload_progress_outer')
        const progressInner = $$('upload_progress_inner')
        const uploadBtn = $$('upload_btn')

        errDiv.className = 'error_msg'
        progressOuter.className = 'progress_outer visible'
        progressInner.style.width = '0%'
        uploadBtn.style.opacity = '0.5'
        uploadBtn.style.pointerEvents = 'none'
        this.uploading = true

        let uploaded = 0
        try {
            if (description != album.description) {
                statusDiv.innerHTML = 'Сохранение описания...'
                await this.ui.requestPost('/api/album/' + encodeURIComponent(albumId),
                                          {'title': album.title,
                                           'description': description,
                                           'tags': album.tags})
            }

            const files = this.selectedFiles
            for (let i = 0; i < files.length; i++) {
                const file = files[i]
                statusDiv.innerHTML = sprintf('Загрузка %d из %d: %s', i + 1, files.length,
                                              escapeHtml(file.name))
                const url = '/api/album/' + encodeURIComponent(albumId) +
                            '/photo?name=' + encodeURIComponent(file.name)
                try {
                    await this.ui.uploadPhoto(url, file, (fraction) => {
                        const total = ((i + fraction) / files.length) * 100
                        progressInner.style.width = total.toFixed(1) + '%'
                    })
                } catch (err) {
                    if (err instanceof Ui.AuthError)
                        throw err
                    throw new ModAlbum.UploadError(
                        sprintf('Файл %s: %s', file.name, err.message))
                }
                uploaded++
            }
            progressInner.style.width = '100%'
            statusDiv.innerHTML = sprintf('Загружено: %d', uploaded)
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            let msg = err.message
            if (err instanceof Ui.NetworkError)
                msg = err.message
            this.errorShow(sprintf('Ошибка загрузки (загружено %d из %d): %s',
                                   uploaded, this.selectedFiles.length, msg))
            statusDiv.innerHTML = ''
        } finally {
            this.uploading = false
            uploadBtn.style.opacity = ''
            uploadBtn.style.pointerEvents = ''
        }

        this.selectedFiles = []
        if (uploaded > 0)
            this.ui.render()
    }

    errorShow(msg) {
        const errDiv = $$('upload_error')
        if (errDiv) {
            errDiv.innerHTML = escapeHtml(msg)
            errDiv.className = 'error_msg visible'
        }
    }

    onFilesSelected() {
        const input = $$('upload_input')
        this.selectedFiles = []
        const listDiv = $$('upload_files')
        listDiv.innerHTML = ''
        if (!input || !input.files)
            return
        for (let i = 0; i < input.files.length; i++) {
            const file = input.files[i]
            this.selectedFiles.push(file)
            const item = document.createElement('div')
            item.className = 'file_item'
            const img = document.createElement('img')
            img.src = URL.createObjectURL(file)
            img.onload = () => URL.revokeObjectURL(img.src)
            const idx = document.createElement('div')
            idx.className = 'file_idx'
            idx.textContent = (i + 1) + '/' + input.files.length
            item.appendChild(img)
            item.appendChild(idx)
            listDiv.appendChild(item)
        }
        const statusDiv = $$('upload_status')
        if (statusDiv)
            statusDiv.textContent = this.selectedFiles.length ?
                sprintf('Выбрано файлов: %d', this.selectedFiles.length) : ''
    }

    onUploadHide() {
        this.uploadVisible = false
        const box = $$('upload_box')
        if (box)
            box.style.display = 'none'
    }

    onUploadShow() {
        this.uploadVisible = true
        const box = $$('upload_box')
        if (box) {
            box.style.display = 'block'
            box.scrollIntoView({behavior: 'smooth'})
        }
    }

    onPhotoEditShow(evData) {
        const photo = this.album.photos.find(p => p.id == evData['id'])
        if (!photo)
            return
        this.photoEditId = photo.id
        $$('photo_edit_name').textContent = photo.name
        $$('photo_edit_text').value = photo.description ? photo.description : ''
        const errDiv = $$('photo_edit_error')
        errDiv.className = 'error_msg'
        errDiv.innerHTML = ''
        const box = $$('photo_edit_box')
        box.style.display = 'block'
        box.scrollIntoView({behavior: 'smooth'})
    }

    onPhotoEditHide() {
        this.photoEditId = null
        const box = $$('photo_edit_box')
        if (box)
            box.style.display = 'none'
    }

    async onPhotoEditSave() {
        if (!this.photoEditId)
            return
        const descInput = $$('photo_edit_text')
        const description = descInput ? descInput.value.trim() : ''
        const errDiv = $$('photo_edit_error')
        const albumId = this.currentAlbumId()
        try {
            await this.ui.requestPost('/api/album/' + encodeURIComponent(albumId) +
                                      '/photo/' + encodeURIComponent(this.photoEditId),
                                      {'description': description})
        } catch (err) {
            if (err instanceof Ui.NetworkError) {
                errDiv.innerHTML = escapeHtml(err.message || err)
                errDiv.className = 'error_msg visible'
                return
            }
            throw err
        }
        this.photoEditId = null
        await this.ui.render()
    }

    async onPhotoDelete(evData) {
        const photo = this.album.photos.find(p => p.id == evData['id'])
        const photoName = photo ? photo.name : evData['id']
        if (!confirm(sprintf('Удалить фотографию «%s»?', photoName)))
            return
        const albumId = this.currentAlbumId()
        await this.ui.requestDelete('/api/album/' + encodeURIComponent(albumId) +
                                    '/photo/' + encodeURIComponent(evData['id']))
        await this.ui.render()
    }

    async onAlbumDelete() {
        if (!confirm(sprintf('Удалить альбом «%s» со всеми фотографиями?', this.album.title)))
            return
        const albumId = this.currentAlbumId()
        await this.ui.requestDelete('/api/album/' + encodeURIComponent(albumId))
        this.ui.redirect('album_list')
    }

    onEditShow() {
        this.editVisible = true
        this.ui.render()
    }

    onEditHide() {
        this.editDone()
    }

    editDone() {
        this.editVisible = false
        const [module, args] = this.ui.urlParse()
        if (args['edit'] !== undefined)
            window.location.hash = mklink('album', {'id': this.currentAlbumId()})
        else
            this.ui.render()
    }

    async onAlbumEditSave() {
        const title = $$('edit_album_title').value.trim()
        const description = $$('edit_album_description').value.trim()
        const tags = $$('edit_album_tags').value.trim()
        const errDiv = $$('edit_album_error')
        if (!title) {
            errDiv.innerHTML = 'Введите название альбома'
            errDiv.className = 'error_msg visible'
            return
        }
        const albumId = this.currentAlbumId()
        try {
            await this.ui.requestPost('/api/album/' + encodeURIComponent(albumId),
                                      {'title': title,
                                       'description': description,
                                       'tags': tags})
        } catch (err) {
            if (err instanceof Ui.NetworkError) {
                errDiv.innerHTML = escapeHtml(err)
                errDiv.className = 'error_msg visible'
                return
            }
            throw err
        }
        this.editDone()
    }

    async onShare() {
        const albumId = this.currentAlbumId()
        await this.ui.requestPost('/api/album/' +
                                  encodeURIComponent(albumId) + '/share',
                                  {'enable': true})
        await this.ui.render()
    }

    async onShareDisable() {
        const albumId = this.currentAlbumId()
        await this.ui.requestPost('/api/album/' + encodeURIComponent(albumId) + '/share',
                                  {'enable': false})
        await this.ui.render()
    }

    uiEventHandler(evType, evData={}) {
        switch (evType) {
        case 'uploadShow':
            return this.onUploadShow()
        case 'uploadHide':
            return this.onUploadHide()
        case 'filesSelected':
            return this.onFilesSelected()
        case 'uploadStart':
            return this.onUploadStart()
        case 'photoDelete':
            return this.onPhotoDelete(evData)
        case 'photoEditShow':
            return this.onPhotoEditShow(evData)
        case 'photoEditHide':
            return this.onPhotoEditHide()
        case 'photoEditSave':
            return this.onPhotoEditSave()
        case 'albumDelete':
            return this.onAlbumDelete()
        case 'editShow':
            return this.onEditShow()
        case 'editHide':
            return this.onEditHide()
        case 'albumEditSave':
            return this.onAlbumEditSave()
        case 'share':
            return this.onShare()
        case 'shareDisable':
            return this.onShareDisable()
        }
    }

    eventHandler(type, data) {}
}
