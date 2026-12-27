import { ModuleBase } from './ModuleBase.js'


/**
 * The "Recently added" page (#recent, 17.17): the last 20 folders that
 *  got new files, the newest first. Every row shows the folder, its
 *  clickable path, who added the files and when; the "+" of the row
 *  opens the newest files of the folder, a click on a file opens it in
 *  the usual viewer of the folder (the same address as in the search
 *  results).
 */
export class ModRecent extends ModuleBase {
    constructor(ui) {
        super(ui, 'recent', 'Недавно добавленные')
    }

    async html(args) {
        const tpl = this.ui.tplOpen('mod_recent.html')
        tpl.assign()
        const resp = await this.ui.requestGet('/api/recent')
        const folders = resp['folders'] || []
        if (!folders.length) {
            tpl.assign('empty', {'empty_text':
                'Пока ничего не добавлено: загрузите медиа через «+Медиа»'})
            return tpl.result()
        }
        tpl.assign('list')
        for (let row of folders)
            tpl.assign('row', {'html': this.folderRowHtml(row)})
        return tpl.result()
    }

    folderRowHtml(row) {
        const tpl = this.ui.tplOpen('w_recent_folder.html')
        const path = row['path'] || ''
        tpl.assign(null, {
            'path': escapeHtml(path),
            'link': escapeHtml(mklink('album_tree', {'path': path})),
            'name': escapeHtml(row['name'] || path),
            'breadcrumbs_html': this.pathHtml(row),
            'meta': escapeHtml(this.metaText(row)),
            'files_html': this.filesHtml(row)})
        const more = Number(row['more'] || 0)
        if (more > 0) {
            tpl.assign('files_more', {'more_text': escapeHtml(sprintf(
                'и ещё %d %s в этой папке', more,
                pluralRu(more, 'файл', 'файла', 'файлов')))})
        }
        return tpl.result()
    }

    // The path of the folder as a chain of links: every level opens it
    pathHtml(row) {
        const crumbs = row['breadcrumbs'] || []
        let html = this.ui.tplRender('w_breadcrumbs.html', 'crumb_link',
                                     {'link': escapeHtml(
                                          mklink('album_tree')),
                                      'title': 'Альбомы'})
        for (let crumb of crumbs) {
            const name = String((crumb && crumb['name']) || '').trim()
            if (!name)
                continue
            html += this.ui.tplRender('w_breadcrumbs.html', 'crumb_sep')
            const link = crumb['path'] ?
                mklink('album_tree', {'path': crumb['path']}) :
                mklink('album_tree')
            html += this.ui.tplRender('w_breadcrumbs.html', 'crumb_link',
                                      {'link': escapeHtml(link),
                                       'title': escapeHtml(name)})
        }
        return html
    }

    // "добавлено 27.12.2026 19:40 · stelhs · 12 фото · 1 видео"
    metaText(row) {
        const parts = []
        if (row['added'])
            parts.push('добавлено ' + fmtDate(row['added']))
        const author = String(row['createdByLogin'] || '').trim()
        if (author)
            parts.push(author)
        const photos = Number(row['photoCount'] || 0)
        const videos = Number(row['videoCount'] || 0)
        if (photos)
            parts.push(sprintf('%d %s', photos,
                               pluralRu(photos, 'фото', 'фото', 'фото')))
        if (videos)
            parts.push(sprintf('%d %s', videos,
                               pluralRu(videos, 'видео', 'видео', 'видео')))
        return parts.join(' \u00b7 ')
    }

    filesHtml(row) {
        const files = row['files'] || []
        const path = row['path'] || ''
        const parts = []
        for (let file of files)
            parts.push(this.fileHtml(file, path))
        return parts.join('')
    }

    fileHtml(file, path) {
        const tpl = this.ui.tplOpen('w_recent_file.html')
        const hash = file['hash'] || ''
        const kind = file['kind'] || 'photo'
        const args = {'path': path}
        if (kind == 'video')
            args['video'] = hash
        else
            args['photo'] = hash
        const meta = []
        const author = String(file['createdByLogin'] || '').trim()
        if (author)
            meta.push(author)
        if (file['added'])
            meta.push(fmtDate(file['added']))
        const thumb = file['thumb'] || file['poster'] || ''
        tpl.assign(null, {
            'link': escapeHtml(mklink('folder', args)),
            'thumb': escapeHtml(thumb),
            'name': escapeHtml(file['name'] || ''),
            'meta': escapeHtml(meta.join(' \u00b7 '))})
        if (!thumb)
            tpl.assign('poster_placeholder')
        if (kind == 'video')
            tpl.assign('video_badge')
        return tpl.result()
    }

    // 17.17: the "+" of a folder opens and hides its files
    onRecentToggle(evData={}) {
        const path = evData['path'] || ''
        const rows = document.querySelectorAll('.recent_row')
        for (let row of rows) {
            if ((row.dataset['path'] || '') != path)
                continue
            const box = row.querySelector('.recent_files')
            const toggle = row.querySelector('.recent_toggle')
            if (!box)
                return
            const show = box.style.display == 'none'
            box.style.display = show ? '' : 'none'
            if (toggle) {
                toggle.textContent = show ? '\u2212' : '+'
                toggle.title = show ? 'Скрыть файлы' : 'Показать файлы'
            }
            return
        }
    }

    uiEventHandler(evType, evData={}) {
        switch (evType) {
        case 'recentToggle':
            return this.onRecentToggle(evData)
        }
    }

    eventHandler(type, data) {}
}
