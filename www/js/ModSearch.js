import { ModuleBase } from './ModuleBase.js'


export class ModSearch extends ModuleBase {
    constructor(ui) {
        super(ui, 'search', 'Поиск')
    }

    async html(args) {
        const query = (args['q'] || '').trim()
        const tpl = this.ui.tplOpen('mod_search.html')
        tpl.assign()

        if (!query) {
            tpl.assign('empty', {'empty_text':
                'Введите запрос в поле поиска вверху страницы'})
            return tpl.result()
        }

        const resp = await this.search(query)
        const folders = resp['folders'] || []
        const photos = resp['photos'] || []

        if (folders.length) {
            tpl.assign('results')
            tpl.assign('folders_results')
            for (let row of folders) {
                tpl.assign('folder_row',
                           {'html': this.folderCardHtml(row)})
            }
        }

        if (photos.length) {
            tpl.assign('results')
            tpl.assign('photos_results')
            for (let row of photos) {
                tpl.assign('photo_row',
                           {'html': this.photoResultHtml(row)})
            }
        }

        if (!folders.length && !photos.length) {
            tpl.assign('empty',
                       {'empty_text': 'По запросу ничего не найдено'})
        }

        return tpl.result()
    }

    folderCardHtml(row) {
        const tpl = this.ui.tplOpen('w_folder_card.html')
        tpl.assign(null, {
            'link': escapeHtml(
                mklink('album_tree', {'path': row['path']})),
            'title': escapeHtml(row['name']),
            'meta': escapeHtml(sprintf('%d фото', row['photoCount']))})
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

    photoResultHtml(row) {
        const desc = row['description'] ? row['description'] : ''
        const tagsText = (row['tags'] || []).map(t => '#' + t).join(' ')
        const tpl = this.ui.tplOpen('w_photo_result.html')
        tpl.assign(null, {
            'link': escapeHtml(mklink('folder', {
                'path': row['folderPath'],
                'photo': row['hash']})),
            'thumb': escapeHtml(row['thumb']),
            'name': escapeHtml(row['name']),
            'description': escapeHtml(desc),
            'tags_text': escapeHtml(tagsText),
            'folder_display':
                escapeHtml(row['folderDisplayPath'] || '')})
        if (desc)
            tpl.assign('description', {'description': escapeHtml(desc)})
        if (tagsText)
            tpl.assign('tags', {'tags_text': escapeHtml(tagsText)})
        return tpl.result()
    }

    async search(query) {
        return await this.ui.requestGet('/api/search', {'q': query})
    }

    uiEventHandler(evType, evData={}) {}

    eventHandler(type, data) {}
}
