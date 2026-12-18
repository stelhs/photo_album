import { lightboxOpen, registerViewerUi } from './PhotoViewer.js'

// Public folder page (share link /s/<shareToken>). Works without login.
class SharePage {
    constructor() {
        this.div = document.getElementById('shareContent')
        this.token = window.location.pathname.split('/').filter(x => x).pop()
    }

    async init() {
        try {
            const resp = await fetch(
                '/api/share/' + encodeURIComponent(this.token))
            const data = await resp.json()
            if (data['status'] != 'ok') {
                this.errorShow(data['reason'] || 'Папка не найдена')
                return
            }
            this.folder = data['folder']
            this.render()
        } catch (err) {
            this.errorShow('Ошибка загрузки: ' + err)
        }
    }

    errorShow(msg) {
        this.div.innerHTML = '<div class="page">' +
                             '<div class="error_msg visible">' +
                             escapeHtml(msg) + '</div></div>'
    }

    render() {
        const folder = this.folder
        let html = '<div class="share_header">'
        html += '<h1>' + escapeHtml(folder.name) + '</h1>'
        if (folder.displayPath)
            html += '<div class="folder_path">' +
                    escapeHtml(folder.displayPath) + '</div>'
        if (folder.description)
            html += '<div class="folder_description" ' +
                    'style="white-space: pre-wrap">' +
                    escapeHtml(folder.description) + '</div>'
        if (folder.tags && folder.tags.length) {
            html += '<div class="tags">' + folder.tags.map(t =>
                '<span class="tag">' + escapeHtml(t) + '</span>').join('') +
                '</div>'
        }
        html += '<div style="font-size: 13px; opacity: 0.7; margin-top: 4px">' +
                folder.photos.length + ' фото</div>'
        html += '</div>'

        if (!folder.photos.length) {
            html += '<div class="empty_note">В этой папке нет фотографий</div>'
            this.div.innerHTML = html
            return
        }

        html += '<div class="photo_grid" id="photo_grid">'
        for (let photo of folder.photos) {
            const desc = photo.description ? photo.description : ''
            const tags = (photo.tags || []).map(t => '#' + t).join(' ')
            html += '<div class="photo_tile">' +
                    '<a class="photo_link" href="' +
                    escapeHtml(photo.url) + '"' +
                    ' data-pswp-width="' + (photo.width || 1200) + '"' +
                    ' data-pswp-height="' + (photo.height || 1200) + '"' +
                    ' data-photo-name="' + escapeHtml(photo.name) + '"' +
                    ' data-pswp-caption="' + escapeHtml(desc) + '"' +
                    ' data-pswp-tags="' + escapeHtml(tags) + '">' +
                    '<img src="' + escapeHtml(photo.thumb) +
                    '" loading="lazy" alt="' +
                    escapeHtml(photo.name) + '"></a>' +
                    (desc ? '<div class="photo_desc">' +
                            escapeHtml(desc) + '</div>' : '') +
                    (tags ? '<div class="photo_tags">' +
                            escapeHtml(tags) + '</div>' : '') +
                    '</div>'
        }
        html += '</div>'
        this.div.innerHTML = html

        this.lightbox = lightboxOpen(document.getElementById('photo_grid'),
                                     registerViewerUi)
    }
}

function escapeHtml(text) {
    if (text === null || text === undefined)
        return ''
    return String(text)
        .split('&').join('&amp;')
        .split('<').join('&lt;')
        .split('>').join('&gt;')
        .split('"').join('&quot;')
        .split("'").join('&#39;')
}

window.addEventListener('load', () => {
    const page = new SharePage()
    page.init()
})
