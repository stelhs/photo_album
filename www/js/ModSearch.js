import { ModuleBase } from './ModuleBase.js'
import { fmtDuration } from './PhotoViewer_Video.js'
import { tagsHtml, tagLink } from './Tags.js'


/**
 * Search results page (#search?q=...): the found folders and media
 *  rows, the paging of the results.
 */
export class ModSearch extends ModuleBase {
    constructor(ui) {
        super(ui, 'search', 'Поиск')
    }

    async html(args) {
        const query = (args['q'] || '').trim()
        // 15.5: a click on a tag opens the search by that tag
        const tag = (args['tag'] || '').trim()
        const tpl = this.ui.tplOpen('mod_search.html')
        tpl.assign()

        if (!query && !tag) {
            tpl.assign('empty', {'empty_text':
                'Введите запрос в поле поиска вверху страницы'})
            return tpl.result()
        }

        const resp = await this.search(query, tag)
        const folders = resp['folders'] || []
        const photos = resp['photos'] || []
        const videos = resp['videos'] || []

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

        if (videos.length) {
            tpl.assign('results')
            tpl.assign('videos_results')
            for (let row of videos) {
                tpl.assign('video_row', {'html': this.videoResultHtml(row)})
            }
        }

        if (!folders.length && !photos.length && !videos.length) {
            tpl.assign('empty',
                       {'empty_text': 'По запросу ничего не найдено'})
        }

        return tpl.result()
    }

    folderCardHtml(row) {
        const tpl = this.ui.tplOpen('w_folder_card.html')
        let meta = sprintf('%d фото', row['photoCount'] || 0)
        if (row['videoCount'])
            meta += sprintf(' \u00b7 %d видео', row['videoCount'])
        if (row['childCount']) {
            meta += sprintf(' \u00b7 %d %s', row['childCount'],
                            pluralRu(row['childCount'], 'подпапка',
                                     'подпапки', 'подпапок'))
        }
        tpl.assign(null, {
            'link': escapeHtml(
                mklink('album_tree', {'path': row['path']})),
            'path': escapeHtml(row['path'] || ''),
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
                tpl.assign('tag', {'title': escapeHtml(tag),
                                   'link': escapeHtml(tagLink(tag))})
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
            'tags_html': tagsHtml(row['tags'] || []),
            'folder_display':
                escapeHtml(row['folderDisplayPath'] || '')})
        if (desc)
            tpl.assign('description', {'description': escapeHtml(desc)})
        if (tagsText)
            tpl.assign('tags', {'tags_text': escapeHtml(tagsText),
                                'tags_html': tagsHtml(row['tags'] || [])})
        return tpl.result()
    }

    // 11.2, 11.3: a found video tile opens the folder in the video
    // viewer on that file
    videoResultHtml(row) {
        const desc = row['description'] ? row['description'] : ''
        const tagsText = (row['tags'] || []).map(t => '#' + t).join(' ')
        const durationText = fmtDuration(row['duration'])
        const metaText = formatSize(row['size'] || 0)
        const tpl = this.ui.tplOpen('w_video_result.html')
        tpl.assign(null, {
            'link': escapeHtml(mklink('folder', {
                'path': row['folderPath'],
                'video': row['hash']})),
            'poster': escapeHtml(row['poster'] || row['thumb'] || ''),
            'name': escapeHtml(row['name']),
            'meta_text': escapeHtml(metaText),
            'duration_text': escapeHtml(durationText),
            'description': escapeHtml(desc),
            'tags_text': escapeHtml(tagsText),
            'folder_display':
                escapeHtml(row['folderDisplayPath'] || '')})
        if (row['poster'] || row['thumb'])
            tpl.assign('poster_img',
                       {'poster': escapeHtml(row['poster'] || row['thumb'])})
        else
            tpl.assign('poster_placeholder')
        if (durationText)
            tpl.assign('duration', {'duration_text': escapeHtml(durationText)})
        if (desc)
            tpl.assign('description', {'description': escapeHtml(desc)})
        if (tagsText)
            tpl.assign('tags', {'tags_text': escapeHtml(tagsText),
                                'tags_html': tagsHtml(row['tags'] || [])})
        return tpl.result()
    }

    async search(query, tag='') {
        const params = {'q': query}
        if (tag)
            params['tag'] = tag
        return await this.ui.requestGet('/api/search', params)
    }

    uiEventHandler(evType, evData={}) {}

    eventHandler(type, data) {}
}
