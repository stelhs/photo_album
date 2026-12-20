import { ModuleBase } from './ModuleBase.js'
import { Ui } from './Ui.js'
import { FolderPicker } from './FolderPicker.js'
import { lightboxOpen, registerViewerUi } from './PhotoViewer.js'


export class ModFolder extends ModuleBase {
    static UploadError = class extends ModuleBase.Error {}

    constructor(ui) {
        super(ui, 'folder', 'Папка')
        this.picker = new FolderPicker(ui)
        this.folder = null
        this.path = ''
        this.editMode = false
        this.selected = new Set()
        this.pathPick = ''
        this.pathPickDisplay = '/'
        this.uploading = false
        this.lightbox = null
        this.photoMetaHash = null
    }

    async html(args) {
        this.path = args['path'] || ''
        if (!this.path) {
            this.stopLightbox()
            const tpl = this.ui.tplOpen('mod_folder.html')
            tpl.assign(null)
            tpl.assign('no_folder')
            return tpl.result()
        }
        this.editMode = false
        this.selected = new Set()
        this.photoMetaHash = null
        this.uploading = false

        const resp = await this.ui.requestGet('/api/folder',
                                              {'path': this.path})
        const folder = resp['folder']
        this.folder = folder
        this.editMode = args['edit'] == '1' && !!folder['canModify']
        this.pathPick = folder['parentPath'] || ''
        const displayNames = (folder['displayPath'] || '').split(' / ')
        if (!folder['parentPath'])
            this.pathPickDisplay = '/'
        else
            this.pathPickDisplay =
                '/' + displayNames.slice(0, -1).join(' / ')

        const tpl = this.ui.tplOpen('mod_folder.html')
        const backLink = folder['parentPath'] ?
            mklink('album_tree', {'path': folder['parentPath']}) :
            mklink('album_tree')
        const editLink = mklink('folder', {'path': this.path, 'edit': '1'})
        const cancelLink = mklink('folder', {'path': this.path})

        let meta = sprintf('%d фото', folder['photoCount'])
        if (folder['childCount']) {
            meta += sprintf(' \u00b7 %d %s', folder['childCount'],
                            pluralRu(folder['childCount'],
                                     'подпапка', 'подпапки', 'подпапок'))
        }

        tpl.assign(null)
        tpl.assign('page_body', {
            'back_link': escapeHtml(backLink),
            'name': escapeHtml(folder['name']),
            'display_path': escapeHtml(folder['displayPath'] || ''),
            'meta': escapeHtml(meta)})

        if (folder['canUpload'])
            tpl.assign('upload_btn')
        if (!this.editMode && folder['canModify']) {
            tpl.assign('edit_btn', {'edit_link': escapeHtml(editLink)})
            if (!folder['shareToken'] &&
                    folder['privacy'] != 'superPrivate')
                tpl.assign('share_btn')
        }
        if (folder['description']) {
            tpl.assign('description',
                       {'description': escapeHtml(folder['description'])})
        }
        const tags = folder['tags'] || []
        if (tags.length) {
            tpl.assign('tags')
            for (let tag of tags)
                tpl.assign('tag', {'title': escapeHtml(tag)})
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
            tpl.assign('photo_meta_box')
        }

        const children = folder['folders'] || []
        if (children.length) {
            tpl.assign('folders_section')
            for (let row of children)
                tpl.assign('folder_tile',
                           {'html': this.folderTileHtml(row)})
        }

        if (this.editMode) {
            tpl.assign('selection_toolbar')
        }

        const photos = folder['photos'] || []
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
        } else {
            tpl.assign('no_photos')
        }

        const result = tpl.result()
        const uploadAuto = args['upload'] == '1'
        const openPhotoHash = args['photo'] || null
        const editMode = this.editMode
        const path = this.path
        setTimeout(() => {
            if (!editMode)
                this.initLightbox(openPhotoHash)
            if (uploadAuto) {
                const linkArgs = {'path': path}
                if (editMode)
                    linkArgs['edit'] = '1'
                try {
                    history.replaceState(null, '',
                                         mklink('folder', linkArgs))
                } catch (err) {}
                this.onUploadShow()
            }
        }, 0)
        return result
    }

    assignShareBox(tpl, folder) {
        tpl.assign('share_box', {
            'share_link': escapeHtml(window.location.origin + '/s/' +
                                     folder['shareToken'])})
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

    folderTileHtml(row) {
        const tpl = this.ui.tplOpen('w_folder_tile.html')
        tpl.assign(null, {
            'link': escapeHtml(
                mklink('album_tree', {'path': row['path']})),
            'title': escapeHtml(row['name']),
            'meta': escapeHtml(sprintf('%d фото', row['photoCount']))})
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
        if (tagsText)
            tpl.assign('tags', {'tags_text': escapeHtml(tagsText)})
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
            'description': escapeHtml(desc),
            'tags_text': escapeHtml(tagsText)})
        if (desc)
            tpl.assign('description', {'description': escapeHtml(desc)})
        if (tagsText)
            tpl.assign('tags', {'tags_text': escapeHtml(tagsText)})
        return tpl.result()
    }

    stopLightbox() {
        if (this.lightbox) {
            try { this.lightbox.destroy() } catch (err) {}
            this.lightbox = null
        }
    }

    initLightbox(openPhotoHash=null) {
        this.stopLightbox()
        const grid = $$('photo_grid')
        if (!grid)
            return
        this.lightbox = lightboxOpen(
            grid, (lightbox, pswp) =>
                registerViewerUi(lightbox, pswp, this.ui))
        if (openPhotoHash && this.lightbox && this.folder) {
            const photos = this.folder['photos'] || []
            const index = photos.findIndex(p => p['hash'] == openPhotoHash)
            if (index >= 0)
                this.lightbox.loadAndOpen(index)
        }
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
    }

    selectionError(msg) {
        const errDiv = $$('selection_error')
        if (errDiv) {
            errDiv.innerHTML = msg ? escapeHtml(msg) : ''
            errDiv.className = msg ? 'error_msg visible' : 'error_msg'
        }
    }

    onUploadShow() {
        const input = $$('folder_upload_input')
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
        const input = $$('folder_upload_input')
        if (input)
            input.value = ''
    }

    uploadErrorShow(msg) {
        const errDiv = $$('upload_error')
        if (errDiv) {
            errDiv.innerHTML = escapeHtml(msg)
            errDiv.className = 'error_msg visible'
        }
    }

    async onFilesSelected() {
        const input = $$('folder_upload_input')
        if (!input || !input.files || !input.files.length)
            return
        if (this.uploading)
            return
        const files = []
        for (let i = 0; i < input.files.length; i++)
            files.push(input.files[i])
        input.value = ''

        const box = $$('upload_box')
        const progressOuter = $$('upload_progress_outer')
        const progressInner = $$('upload_progress_inner')
        const statusDiv = $$('upload_status')
        const errDiv = $$('upload_error')
        if (errDiv) {
            errDiv.className = 'error_msg'
            errDiv.innerHTML = ''
        }
        if (box)
            box.style.display = 'block'
        if (box)
            box.scrollIntoView({behavior: 'smooth'})
        progressOuter.className = 'progress_outer visible'
        progressInner.style.width = '0%'
        statusDiv.innerHTML = 'Загрузка...'
        this.uploading = true

        let uploaded = 0
        try {
            for (let i = 0; i < files.length; i++) {
                const file = files[i]
                statusDiv.innerHTML =
                    sprintf('Загрузка %d из %d: %s', i + 1, files.length,
                            escapeHtml(file.name))
                const url = '/api/folder/photo?path=' +
                            encodeURIComponent(this.path) +
                            '&name=' + encodeURIComponent(file.name)
                try {
                    await this.ui.uploadPhoto(url, file, (fraction) => {
                        const total = ((i + fraction) / files.length) * 100
                        progressInner.style.width = total.toFixed(1) + '%'
                    })
                } catch (err) {
                    if (err instanceof Ui.AuthError)
                        throw err
                    throw new Ui.NetworkError(
                        sprintf('Файл %s: %s', file.name,
                                err.message || err))
                }
                uploaded++
            }
            progressInner.style.width = '100%'
            statusDiv.innerHTML = sprintf('Загружено: %d', uploaded)
        } catch (err) {
            this.uploading = false
            if (err instanceof Ui.AuthError)
                throw err
            this.uploadErrorShow(sprintf(
                'Ошибка загрузки (загружено %d из %d): %s',
                uploaded, files.length, err.message || err))
            statusDiv.innerHTML = ''
            return
        }
        this.uploading = false
        await this.ui.render()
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
            const link = mklink('folder', {'path': resp['path']})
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
        try {
            const resp = await this.ui.requestPost('/api/folder/share', {
                'path': this.path, 'enable': true})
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
            alert(sprintf('Обновлено фото: %d', resp['updated'] || 0))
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
            if (move) {
                let msg = sprintf('Перенесено фото: %d',
                                  resp['moved'] || 0)
                if (skipped)
                    msg += sprintf('; уже были в целевой папке: %d',
                                   skipped)
                alert(msg)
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
                let msg = sprintf('Скопировано фото: %d',
                                  resp['copied'] || 0)
                if (skipped)
                    msg += sprintf('; уже были в целевой папке: %d',
                                   skipped)
                alert(msg)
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

    async onPhotoMetaShow(evData) {
        const hash = evData['hash']
        const photo = (this.folder['photos'] || []).find(p => p['hash'] == hash)
        if (!photo)
            return
        this.photoMetaHash = hash
        const nameEl = $$('photo_meta_name')
        if (nameEl)
            nameEl.textContent = photo['name']
        const descEl = $$('photo_meta_description')
        if (descEl)
            descEl.value = photo['description'] ? photo['description'] : ''
        const tagsEl = $$('photo_meta_tags')
        if (tagsEl)
            tagsEl.value = (photo['tags'] || []).join(', ')
        const privField = $$('photo_meta_privacy_field')
        const privSel = $$('photo_meta_privacy')
        if (privField && privSel) {
            if (this.folder && this.folder['isAdmin']) {
                privField.style.display = ''
                privSel.value = photo['privacy'] || 'public'
            } else {
                privField.style.display = 'none'
            }
        }
        const errEl = $$('photo_meta_error')
        if (errEl) {
            errEl.className = 'error_msg'
            errEl.innerHTML = ''
        }
        const box = $$('photo_meta_box')
        if (box) {
            box.style.display = 'block'
            box.scrollIntoView({behavior: 'smooth'})
        }
        await this.loadPhotoFolders(hash)
    }

    async loadPhotoFolders(hash) {
        const listDiv = $$('photo_meta_folders')
        if (!listDiv)
            return
        const tpl = this.ui.tplOpen('w_photo_folders.html')
        tpl.assign(null)
        try {
            const resp = await this.ui.requestGet('/api/photo/' +
                                                  encodeURIComponent(hash) +
                                                  '/folders')
            const rows = resp['folders'] || []
            if (!rows.length) {
                tpl.assign('folders_empty')
            } else {
                tpl.assign('folders')
                for (let row of rows) {
                    const display = row['displayPath'] ?
                        '/ ' + row['displayPath'] : '/'
                    tpl.assign('folder',
                               {'display': escapeHtml(display)})
                }
            }
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            tpl.assign('folders_error',
                       {'message': escapeHtml(err.message || err)})
        }
        listDiv.innerHTML = tpl.result()
    }

    onPhotoMetaHide() {
        this.photoMetaHash = null
        const box = $$('photo_meta_box')
        if (box)
            box.style.display = 'none'
    }

    async onPhotoMetaSave() {
        if (!this.photoMetaHash)
            return
        const descEl = $$('photo_meta_description')
        const tagsEl = $$('photo_meta_tags')
        const errEl = $$('photo_meta_error')
        const description = descEl ? descEl.value.trim() : ''
        const tags = tagsEl ? tagsEl.value.trim() : ''
        if (errEl) {
            errEl.className = 'error_msg'
            errEl.innerHTML = ''
        }
        const payload = {'hash': this.photoMetaHash,
                         'description': description,
                         'tags': tags}
        const privSel = $$('photo_meta_privacy')
        if (privSel && this.folder && this.folder['isAdmin'])
            payload['privacy'] = privSel.value
        try {
            await this.ui.requestPost('/api/photo/update', payload)
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            if (errEl) {
                errEl.innerHTML = escapeHtml(err.message || err)
                errEl.className = 'error_msg visible'
            }
            return
        }
        this.onPhotoMetaHide()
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
        case 'photoSelect':
            return this.onPhotoSelect(evData)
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
        case 'photoMetaHide':
            return this.onPhotoMetaHide()
        case 'photoMetaSave':
            return this.onPhotoMetaSave()
        }
    }

    eventHandler(type, data) {}
}
