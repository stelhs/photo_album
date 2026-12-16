import { ModuleBase } from './ModuleBase.js'
import { Ui } from './Ui.js'


export class ModAlbumList extends ModuleBase {
    constructor(ui) {
        super(ui, 'album_list', 'Фотоальбом');
        this.query = ''
        this.uploading = false
    }

    async html(args) {
        if (args['q'] !== undefined)
            this.query = args['q']

        const resp = await this.search(this.query)
        const list = resp['albums'] || []
        const photos = resp['photos'] || []
        const tpl = this.ui.tplOpen('mod_album_list.html')
        tpl.assign()

        if (this.query && list.length)
            tpl.assign('albums_title', {'albums_title': 'Найденные альбомы'})

        for (let row of list) {
            const tagsHtml = (row['tags'] && row['tags'].length) ?
                '<div class="tags">' + row['tags'].map(t =>
                    '<span class="tag">' + escapeHtml(t) + '</span>').join('') + '</div>' : ''
            const descHtml = row['description'] ?
                '<div class="album_desc">' + escapeHtml(row['description']) + '</div>' : ''
            const coverHtml = row['cover'] ?
                '<img src="' + escapeHtml(row['cover']) + '" loading="lazy">' : 'нет фото'

            tpl.assign('album_row', {
                'link': mklink('album', {'id': row['id']}),
                'title': escapeHtml(row['title']),
                'cover_html': coverHtml,
                'description_html': descHtml,
                'tags_html': tagsHtml,
                'photo_count': row['photoCount'],
                'updated': fmtDate(row['updated'])})
        }

        if (photos.length) {
            tpl.assign('photo_results')
            for (let row of photos) {
                const desc = row['description'] ? row['description'] : ''
                tpl.assign('photo_result_row', {
                    'link': mklink('album', {'id': row['albumId'],
                                             'photo': row['id']}),
                    'thumb': escapeHtml(row['thumb']),
                    'name': escapeHtml(row['name']),
                    'description_html': desc ?
                        '<div class="photo_desc">' + escapeHtml(desc) + '</div>' : '',
                    'album_title': escapeHtml(row['albumTitle'] || '')})
            }
        }

        if (!list.length && !photos.length) {
            if (this.query)
                tpl.assign('empty', {'empty_text': 'По запросу ничего не найдено'})
            else
                tpl.assign('empty', {'empty_text': 'Альбомов пока нет. Нажмите «ЗАГРУЗИТЬ», чтобы загрузить первые фотографии.'})
        }

        const result = tpl.result()
        setTimeout(() => {
            const input = $$('search_input')
            if (input) {
                input.value = this.query
                input.addEventListener('keydown', (e) => {
                    if (e.key == 'Enter')
                        this.ui.pushUiEvent('search')
                })
            }
        }, 0)
        return result
    }

    async albumsList(query='') {
        const params = {}
        if (query)
            params['q'] = query
        const resp = await this.ui.requestGet('/api/albums', params)
        return resp
    }

    // Без запроса — просто список альбомов. С запросом — ищем и альбомы,
    // и отдельные фотографии.
    async search(query='') {
        if (!query)
            return await this.albumsList('')
        const resp = await this.ui.requestGet('/api/search', {'q': query})
        return resp
    }

    onSearch() {
        const input = $$('search_input')
        const q = input ? input.value.trim() : ''
        this.query = q
        const link = q ? mklink('album_list', {'q': q}) : mklink('album_list')
        if (window.location.hash == link)
            this.ui.render()
        else
            window.location.hash = link
    }

    onUploadShow() {
        const input = $$('upload_files_input')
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
        const input = $$('upload_files_input')
        if (input)
            input.value = ''
    }

    async onUploadFilesSelected() {
        const input = $$('upload_files_input')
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
        if (box)
            box.style.display = 'block'
        errDiv.className = 'error_msg'
        progressOuter.className = 'progress_outer visible'
        progressInner.style.width = '0%'
        statusDiv.innerHTML = 'Создание альбома...'
        this.uploading = true

        let albumId = null
        let uploaded = 0
        try {
            // album is created with an empty title: the server sets current date
            const resp = await this.ui.requestPost('/api/album',
                                                   {'title': '',
                                                    'description': '',
                                                    'tags': ''})
            albumId = resp['album']['id']
            for (let i = 0; i < files.length; i++) {
                const file = files[i]
                statusDiv.innerHTML = sprintf('Загрузка %d из %d: %s', i + 1,
                                              files.length, escapeHtml(file.name))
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
                    throw new Ui.NetworkError(sprintf('Файл %s: %s', file.name,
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
            const msg = sprintf('Ошибка загрузки (загружено %d из %d): %s',
                                uploaded, files.length, err.message || err)
            errDiv.innerHTML = escapeHtml(msg)
            if (albumId)
                errDiv.innerHTML += ' <a class="btn btn_small" href="' +
                    mklink('album', {'id': albumId}) + '">Открыть альбом</a>'
            errDiv.className = 'error_msg visible'
            statusDiv.innerHTML = ''
            return
        }
        this.uploading = false
        // open the album with the metadata form: title, description, tags
        window.location.hash = mklink('album', {'id': albumId, 'edit': '1'})
    }

    uiEventHandler(evType, evData={}) {
        switch (evType) {
        case 'search':
            return this.onSearch()
        case 'uploadShow':
            return this.onUploadShow()
        case 'uploadHide':
            return this.onUploadHide()
        case 'uploadFilesSelected':
            return this.onUploadFilesSelected()
        }
    }

    eventHandler(type, data) {}
}
