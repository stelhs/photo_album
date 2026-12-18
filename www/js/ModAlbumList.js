import { ModuleBase } from './ModuleBase.js'
import { Ui } from './Ui.js'


export class ModAlbumList extends ModuleBase {
    constructor(ui) {
        super(ui, 'album_list', 'Фотоальбом')
    }

    async html(args) {
        const resp = await this.ui.requestGet('/api/folders')
        const all = resp['folders'] || []
        const list = all.filter(row => !row['parentPath'])

        const tpl = this.ui.tplOpen('mod_album_list.html')
        tpl.assign()

        for (let row of list) {
            const tagsHtml = (row['tags'] && row['tags'].length) ?
                '<div class="tags">' + row['tags'].map(t =>
                    '<span class="tag">' + escapeHtml(t) +
                    '</span>').join('') + '</div>' : ''
            const descHtml = row['description'] ?
                '<div class="album_desc">' + escapeHtml(row['description']) +
                '</div>' : ''
            const coverHtml = row['cover'] ?
                '<img src="' + escapeHtml(row['cover']) +
                '" loading="lazy">' : 'нет фото'
            let meta = sprintf('%d фото', row['photoCount'])
            if (row['childCount'])
                meta += sprintf(' &middot; %d %s', row['childCount'],
                                pluralRu(row['childCount'],
                                         'подпапка', 'подпапки', 'подпапок'))

            tpl.assign('folder_row', {
                'link': escapeHtml(mklink('folder', {'path': row['path']})),
                'title': escapeHtml(row['name']),
                'cover_html': coverHtml,
                'description_html': descHtml,
                'tags_html': tagsHtml,
                'meta': meta})
        }

        if (!list.length) {
            tpl.assign('empty', {'empty_text':
                'Папок пока нет. Нажмите «Добавить фото», чтобы создать ' +
                'папку ' +
                'с текущей датой, или «Новая папка».'})
        }

        return tpl.result()
    }

    errorShow(msg) {
        const errDiv = $$('album_list_error')
        if (errDiv) {
            errDiv.innerHTML = escapeHtml(msg)
            errDiv.className = 'error_msg visible'
        }
    }

    async onFolderAddDate() {
        try {
            const resp = await this.ui.requestPost('/api/folder/date', {})
            window.location.hash = mklink('folder', {'path': resp['path'],
                                                     'upload': '1'})
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            this.errorShow(err.message || err)
        }
    }

    async onFolderCreate() {
        const name = prompt('Название новой папки')
        if (name === null || !name.trim())
            return
        try {
            const resp = await this.ui.requestPost('/api/folder', {
                'parentPath': '', 'name': name.trim()})
            window.location.hash = mklink('folder', {'path': resp['path']})
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            this.errorShow(err.message || err)
        }
    }

    uiEventHandler(evType, evData={}) {
        switch (evType) {
        case 'folderAddDate':
            return this.onFolderAddDate()
        case 'folderCreate':
            return this.onFolderCreate()
        }
    }

    eventHandler(type, data) {}
}
