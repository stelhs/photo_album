import { lightboxOpen, registerViewerUi } from './PhotoViewer.js'

// Public album page (share link /s/<shareToken>). Works without login.
class SharePage {
    constructor() {
        this.div = document.getElementById('shareContent')
        this.token = window.location.pathname.split('/').filter(x => x).pop()
    }

    async init() {
        try {
            const resp = await fetch('/api/share/' + encodeURIComponent(this.token))
            const data = await resp.json()
            if (data['status'] != 'ok') {
                this.errorShow(data['reason'] || 'Альбом не найден')
                return
            }
            this.album = data['album']
            this.render()
        } catch (err) {
            this.errorShow('Ошибка загрузки: ' + err)
        }
    }

    errorShow(msg) {
        this.div.innerHTML = '<div class="page"><div class="error_msg visible">' +
                             escapeHtml(msg) + '</div></div>'
    }

    render() {
        const album = this.album
        let html = '<div class="share_header">'
        html += '<h1>' + escapeHtml(album.title) + '</h1>'
        if (album.description)
            html += '<div class="album_description" style="white-space: pre-wrap">' +
                    escapeHtml(album.description) + '</div>'
        html += '<div style="font-size: 13px; opacity: 0.7; margin-top: 4px">' +
                album.photos.length + ' фото</div>'
        html += '</div>'

        if (!album.photos.length) {
            html += '<div class="empty_note">В этом альбоме нет фотографий</div>'
            this.div.innerHTML = html
            return
        }

        html += '<div class="photo_grid" id="photo_grid">'
        for (let photo of album.photos) {
            const desc = photo.description ? photo.description : ''
            html += '<div class="photo_tile">' +
                    '<a class="photo_link" href="' + escapeHtml(photo.url) + '"' +
                    ' data-pswp-width="' + (photo.width || 1200) + '"' +
                    ' data-pswp-height="' + (photo.height || 1200) + '"' +
                    ' data-photo-name="' + escapeHtml(photo.name) + '"' +
                    ' data-pswp-caption="' + escapeHtml(desc) + '">' +
                    '<img src="' + escapeHtml(photo.thumb) + '" loading="lazy" alt="' +
                    escapeHtml(photo.name) + '"></a>' +
                    (desc ? '<div class="photo_desc">' + escapeHtml(desc) + '</div>' : '') +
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
