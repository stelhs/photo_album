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
            return '<div class="page"><div class="empty_note">' +
                   'Папка не выбрана. ' +
                   '<a href="#album_list">К списку папок</a>' +
                   '</div></div>'
        }
        this.editMode = args['edit'] == '1'
        this.selected = new Set()
        this.photoMetaHash = null
        this.uploading = false

        const resp = await this.ui.requestGet('/api/folder',
                                              {'path': this.path})
        const folder = resp['folder']
        this.folder = folder
        this.pathPick = folder['parentPath'] || ''
        const displayNames = (folder['displayPath'] || '').split(' / ')
        if (!folder['parentPath'])
            this.pathPickDisplay = '/'
        else
            this.pathPickDisplay = '/' + displayNames.slice(0, -1).join(' / ')

        const tpl = this.ui.tplOpen('mod_folder.html')
        const backLink = folder['parentPath'] ?
            mklink('folder', {'path': folder['parentPath']}) :
            mklink('album_list')
        const editLink = mklink('folder', {'path': this.path, 'edit': '1'})
        const cancelLink = mklink('folder', {'path': this.path})

        const tagsHtml = (folder['tags'] && folder['tags'].length) ?
            '<div class="tags">' + folder['tags'].map(t =>
                '<span class="tag">' + escapeHtml(t) + '</span>').join('') +
            '</div>' : ''
        const descHtml = folder['description'] ?
            '<div class="folder_description">' +
            escapeHtml(folder['description']) + '</div>' : ''
        let meta = sprintf('%d фото', folder['photoCount'])
        if (folder['childCount'])
            meta += sprintf(' &middot; %d %s', folder['childCount'],
                            pluralRu(folder['childCount'],
                                     'подпапка', 'подпапки', 'подпапок'))

        tpl.assign(null, {
            'toolbar_html': this.toolbarHtml(backLink, editLink),
            'name': escapeHtml(folder['name']),
            'display_path': escapeHtml(folder['displayPath'] || ''),
            'description_html': descHtml,
            'tags_html': tagsHtml,
            'meta': meta,
            'folders_html': this.foldersHtml(folder['folders'] || []),
            'selection_html': this.editMode ? this.selectionHtml() : ''})

        if (folder['shareToken'])
            tpl.assign('share_box', {
                'share_link': escapeHtml(window.location.origin + '/s/' +
                                         folder['shareToken'])})

        if (this.editMode) {
            tpl.assign('edit_box', {
                'name': escapeHtml(folder['name']),
                'description': escapeHtml(folder['description'] || ''),
                'tags_text': escapeHtml((folder['tags'] || []).join(', ')),
                'parent_display': escapeHtml(this.pathPickDisplay),
                'cancel_link': escapeHtml(cancelLink)})
            tpl.assign('photo_meta_box')
        }

        tpl.assign('upload_box')

        const photos = folder['photos'] || []
        if (photos.length) {
            if (this.editMode) {
                tpl.assign('photo_edit_grid')
                for (let photo of photos)
                    tpl.assign('photo_edit_row', this.photoEditRow(photo))
            } else {
                tpl.assign('photo_grid')
                for (let photo of photos)
                    tpl.assign('photo_row', this.photoRow(photo))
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
                    history.replaceState(null, '', mklink('folder', linkArgs))
                } catch (err) {}
                this.onUploadShow()
            }
        }, 0)
        return result
    }

    toolbarHtml(backLink, editLink) {
        let html = '<div class="toolbar">'
        html += '<a class="btn btn_small btn_gray" href="' +
                escapeHtml(backLink) + '">Назад</a>'
        html += '<a class="btn" onclick="ui.pushUiEvent(\'uploadShow\')">' +
                'Добавить фото</a>'
        if (!this.editMode) {
            html += '<a class="btn btn_small" href="' + escapeHtml(editLink) +
                    '">Редактировать папку</a>'
            if (!this.folder.shareToken)
                html += '<a class="btn btn_small btn_gray" ' +
                        'onclick="ui.pushUiEvent(\'shareEnable\')">' +
                        'Поделиться</a>'
        }
        html += '</div>'
        return html
    }

    foldersHtml(children) {
        if (!children.length)
            return ''
        let html = '<div class="section_title">Подпапки</div>'
        html += '<div class="folder_tiles">'
        for (let row of children) {
            html += '<div class="folder_tile" ' +
                    'onclick="window.location.hash=\'' +
                    escapeHtml(mklink('folder', {'path': row['path']})) + '\'">'
            html += '<div class="folder_tile_cover">'
            if (row['cover'])
                html += '<img src="' + escapeHtml(row['cover']) +
                        '" loading="lazy">'
            html += '</div>'
            html += '<div class="folder_tile_name">' +
                    escapeHtml(row['name']) + '</div>'
            html += '<div class="folder_tile_meta">' +
                    sprintf('%d фото', row['photoCount']) + '</div>'
            html += '</div>'
        }
        html += '</div>'
        return html
    }

    selectionHtml() {
        let html = '<div class="toolbar selection_toolbar">'
        html += '<a class="btn btn_small btn_gray" ' +
                'onclick="ui.pushUiEvent(\'selectAll\')">Выбрать все</a>'
        html += '<a class="btn btn_small btn_gray" ' +
                'onclick="ui.pushUiEvent(\'selectNone\')">Снять выделение</a>'
        html += '<a class="btn btn_small" ' +
                'onclick="ui.pushUiEvent(\'copySelected\')">' +
                'Скопировать в папку...</a>'
        html += '<a class="btn btn_small" ' +
                'onclick="ui.pushUiEvent(\'moveSelected\')">' +
                'Перенести в папку...</a>'
        html += '<a class="btn btn_small" ' +
                'onclick="ui.pushUiEvent(\'tagsSelected\')">' +
                'Задать теги...</a>'
        html += '</div>'
        html += '<div class="error_msg" id="selection_error"></div>'
        return html
    }

    photoRow(photo) {
        const desc = photo['description'] ? photo['description'] : ''
        const tags = photo['tags'] || []
        const tagsText = tags.map(t => '#' + t).join(' ')
        return {'url': escapeHtml(photo['url']),
                'thumb': escapeHtml(photo['thumb']),
                'width': photo['width'] ? photo['width'] : 1200,
                'height': photo['height'] ? photo['height'] : 1200,
                'name': escapeHtml(photo['name']),
                'description': escapeHtml(desc),
                'description_html': desc ?
                    '<div class="photo_desc">' + escapeHtml(desc) +
                    '</div>' : '',
                'tags_text': escapeHtml(tagsText),
                'tags_html': tagsText ?
                    '<div class="photo_tags">' + escapeHtml(tagsText) +
                    '</div>' : ''}
    }

    photoEditRow(photo) {
        const row = this.photoRow(photo)
        row['hash'] = escapeHtml(photo['hash'])
        return row
    }

    initLightbox(openPhotoHash=null) {
        if (this.lightbox) {
            try { this.lightbox.destroy() } catch (err) {}
            this.lightbox = null
        }
        const grid = $$('photo_grid')
        if (!grid)
            return
        this.lightbox = lightboxOpen(grid, registerViewerUi)
        if (openPhotoHash && this.lightbox && this.folder) {
            const photos = this.folder['photos'] || []
            const index = photos.findIndex(p => p['hash'] == openPhotoHash)
            if (index >= 0)
                this.lightbox.loadAndOpen(index)
        }
    }

    applySelectionDom() {
        const tiles = document.querySelectorAll('#photo_edit_grid .photo_tile')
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
                statusDiv.innerHTML = sprintf('Загрузка %d из %d: %s',
                                              i + 1, files.length,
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
                    throw new Ui.NetworkError(sprintf('Файл %s: %s',
                                                      file.name,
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
        try {
            const resp = await this.ui.requestPost('/api/folder/update', {
                'path': this.path,
                'name': name,
                'description': description,
                'tags': tags,
                'parentPath': this.pathPick})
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
        if (!confirm(sprintf('Удалить папку «%s» со всем содержимым?',
                             this.folder['name'])))
            return
        try {
            await this.deleteFolderAndGoParent()
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            this.selectionError(err.message || err)
        }
    }

    async deleteFolderAndGoParent() {
        const parentPath = this.folder['parentPath'] || ''
        await this.ui.requestPost('/api/folder/delete', {'path': this.path})
        const link = parentPath ? mklink('folder', {'path': parentPath}) :
                                  mklink('album_list')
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
            'title': move ? 'Перенести в папку...' : 'Скопировать в папку...',
            'selectedPath': '',
            'rootSelectable': false})
        if (!target)
            return
        const linkNames = Array.from(this.selected)
        const url = move ? '/api/folder/photos/move' : '/api/folder/photos/copy'
        try {
            const resp = await this.ui.requestPost(url, {
                'path': this.path,
                'targetPath': target['path'],
                'linkNames': linkNames})
            const skipped = (resp['skipped'] || []).length
            if (move) {
                let msg = sprintf('Перенесено фото: %d', resp['moved'] || 0)
                if (skipped)
                    msg += sprintf('; уже были в целевой папке: %d', skipped)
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
                let msg = sprintf('Скопировано фото: %d', resp['copied'] || 0)
                if (skipped)
                    msg += sprintf('; уже были в целевой папке: %d', skipped)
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
        try {
            const resp = await this.ui.requestGet('/api/photo/' +
                                                  encodeURIComponent(hash) +
                                                  '/folders')
            const rows = resp['folders'] || []
            if (!rows.length) {
                listDiv.innerHTML = '<div class="empty_note">' +
                    'Фото не найдено ни в одной папке</div>'
                return
            }
            let html = ''
            for (let row of rows) {
                html += '<div class="photo_meta_folder">'
                html += '<span>' +
                        escapeHtml('/' + (row['displayPath'] || '')) +
                        '</span>'
                html += '<span class="tree_album_unlink" data-path="' +
                        escapeHtml(row['path']) + '" data-linkname="' +
                        escapeHtml(row['linkName']) +
                        '" onclick="ui.pushUiEvent(' +
                        '\'photoRemoveFromFolder\', this.dataset)">' +
                        '&times;</span>'
                html += '</div>'
            }
            listDiv.innerHTML = html
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            listDiv.innerHTML = '<div class="error_msg visible">' +
                                escapeHtml(err.message || err) + '</div>'
        }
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
        try {
            await this.ui.requestPost('/api/photo/update', {
                'hash': this.photoMetaHash,
                'description': description,
                'tags': tags})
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

    async onPhotoRemoveFromFolder(evData) {
        const path = evData['path']
        const linkName = evData['linkname']
        if (!path || !linkName)
            return
        try {
            await this.ui.requestPost('/api/folder/photo/delete', {
                'path': path, 'linkName': linkName})
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            const errEl = $$('photo_meta_error')
            if (errEl) {
                errEl.innerHTML = escapeHtml(err.message || err)
                errEl.className = 'error_msg visible'
            }
            return
        }
        if (path == this.path) {
            await this.ui.render()
            return
        }
        await this.loadPhotoFolders(this.photoMetaHash)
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
        case 'photoRemoveFromFolder':
            return this.onPhotoRemoveFromFolder(evData)
        }
    }

    eventHandler(type, data) {}
}
