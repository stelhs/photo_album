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
                const tagsHtml = (row['tags'] && row['tags'].length) ?
                    '<div class="tags">' + row['tags'].map(t =>
                        '<span class="tag">' + escapeHtml(t) +
                        '</span>').join('') +
                    '</div>' : ''
                const descHtml = row['description'] ?
                    '<div class="album_desc">' +
                    escapeHtml(row['description']) + '</div>' : ''
                const coverHtml = row['cover'] ?
                    '<img src="' + escapeHtml(row['cover']) +
                    '" loading="lazy">' :
                    'нет фото'
                tpl.assign('folder_row', {
                    'link': escapeHtml(mklink('folder', {'path': row['path']})),
                    'title': escapeHtml(row['name']),
                    'cover_html': coverHtml,
                    'description_html': descHtml,
                    'tags_html': tagsHtml,
                    'meta': sprintf('%d фото', row['photoCount'])})
            }
        }

        if (photos.length) {
            tpl.assign('results')
            tpl.assign('photos_results')
            for (let row of photos) {
                const desc = row['description'] ? row['description'] : ''
                const tags = (row['tags'] || []).map(t => '#' + t).join(' ')
                tpl.assign('photo_row', {
                    'link': escapeHtml(mklink('folder', {
                        'path': row['folderPath'],
                        'photo': row['hash']})),
                    'thumb': escapeHtml(row['thumb']),
                    'name': escapeHtml(row['name']),
                    'description_html': desc ?
                        '<div class="photo_desc">' + escapeHtml(desc) +
                        '</div>' : '',
                    'tags_html': tags ?
                        '<div class="photo_tags">' + escapeHtml(tags) +
                        '</div>' : '',
                    'folder_display':
                        escapeHtml(row['folderDisplayPath'] || '')})
            }
        }

        if (!folders.length && !photos.length) {
            tpl.assign('empty', {'empty_text': 'По запросу ничего не найдено'})
        }

        return tpl.result()
    }

    async search(query) {
        return await this.ui.requestGet('/api/search', {'q': query})
    }

    uiEventHandler(evType, evData={}) {}

    eventHandler(type, data) {}
}
