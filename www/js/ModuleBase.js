import { applyViewerMeta, applyViewerRotated, holdViewerInput,
         lightboxOpen, mediaHashOfUrl, notify, priorityUrl,
         registerViewerUi }
    from './PhotoViewer.js'
import { cameraLabel } from './Caption.js'
import { FolderPicker } from './FolderPicker.js'
import { Ui } from './Ui.js'


/**
 * The base class of a SPA page module: the module name, its title,
 *  the URL args, the clock of the polling and the uiEventHandler
 *  dispatch (events of the top bar and of the page).
 *
 * 11.3.2: the pencil and the bin of the viewer (PhotoViewer) work
 * through the page module: it knows the folder that holds the photo, so
 * the card of the photo and its deletion live here.
 */
export class ModuleBase {
    static Error = class extends Error {}

    constructor(ui, name, menuName=null) {
        this.ui = ui
        this._name = name
        this._menuName = menuName
        // 21.7: the slide to open after the page is drawn again (the
        // viewer after a photo was deleted)
        this.pendingOpenIndex = null
    }

    name() {
        return this._name
    }

    menuName() {
        return this._menuName
    }

    eventHandler(type, data) {}

    uiEventHandler(evType, evData={}) {}

    // The viewer of the module (PhotoSwipe); the pages that have one
    // redefine this method
    stopLightbox() {}

    // 11.3.2: the options the module gives to the viewer: the pencil
    // opens the card of the photo on the screen, the bin deletes it,
    // the folder button copies it into another folder (11.17)
    // 'photoLink' - 11.12: the address of the photo inside this folder
    // (the viewer copies it to the clipboard)
    viewerOptions() {
        return {
            'onEdit': (data) => this.openSlideCard(data),
            'onDelete': (data) => this.deleteSlidePhoto(data),
            'onCopyToFolder': (data) => this.copySlidePhoto(data),
            'photoLink': (hash, path) =>
                this.slideLinkUrl(hash, path || this.path || '')}
    }

    // 11.25: how many photos and videos the subfolders keep: the line of
    // the tile "Смотреть всё" ("N фото · M видео в подпапках")
    allMediaText(folder) {
        const photos = folder['allPhotosCount'] || 0
        const videos = folder['allVideosCount'] || 0
        let text = sprintf('%d фото', photos)
        if (videos)
            text += sprintf(' \u00b7 %d видео', videos)
        return text + ' в подпапках'
    }

    // 11.25: the address of the page "Смотреть всё" of this folder
    allPageLink() {
        return mklink('all', {'path': this.path || ''})
    }

    // 11.24/11.25: the tile "Смотреть всё" (the folder page): a link to
    // the page of all media of the subfolders of this folder
    allTileHtml(folder) {
        const tpl = this.ui.tplOpen('w_folder_all_tile.html')
        tpl.assign(null, {
            'cover': escapeHtml(folder['allCover'] || ''),
            'all_link': escapeHtml(this.allPageLink()),
            'meta': escapeHtml(this.allMediaText(folder))})
        if (folder['allCover'])
            tpl.assign('cover_img', {'cover': escapeHtml(folder['allCover'])})
        return tpl.result()
    }

    // 11.24/11.25: the card "Смотреть всё" (the "Albums" page): the same
    // page, as the first card apart from the folder cards
    allCardHtml(folder) {
        const tpl = this.ui.tplOpen('w_folder_all_card.html')
        tpl.assign(null, {
            'cover': escapeHtml(folder['allCover'] || ''),
            'all_link': escapeHtml(this.allPageLink()),
            'meta': escapeHtml(this.allMediaText(folder))})
        if (folder['allCover'])
            tpl.assign('cover_img', {'cover': escapeHtml(folder['allCover'])})
        return tpl.result()
    }

    // 11.24/11.25: the rows of the viewer of the whole subtree of this
    // folder: the photos of all folders of it, one after another (in
    // portions of 500 rows)
    async viewAllRows() {
        const rows = []
        let offset = 0
        while (true) {
            const resp = await this.ui.requestGet('/api/folder/all-photos', {
                'path': this.path, 'offset': offset, 'limit': 500})
            const page = resp['photos'] || []
            const total = resp['total'] || 0
            for (let row of page)
                rows.push(row)
            offset += page.length
            if (!page.length || offset >= total || offset >= 10000)
                break
        }
        return rows
    }

    // 11.24/11.25: the viewer of the whole subtree of this folder (the
    // photos of all folders of it, one after another and around the
    // circle); startHash opens the viewer on that very photo (a click on
    // a tile of the page "Смотреть всё"). The rows are handed to the
    // viewer as its slides
    async onViewAll(startHash=null) {
        if (!this.path)
            return
        let rows = []
        try {
            rows = await this.viewAllRows()
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            this.ui.topStatus('Не удалось открыть фотографии: ' +
                              (err.message || err))
            return
        }
        if (!rows.length) {
            this.ui.topStatus('В подпапках пока нет фотографий')
            return
        }
        this.stopLightbox()
        const token = (this._lightboxToken = (this._lightboxToken || 0) + 1)
        const options = this.viewerOptions()
        // 11.24: the mode of the viewer: random next photo and the way
        // back along the shown ones; the pencil, the bin and the link
        // of a photo know its own folder (folderPath). 11.25: the bin
        // works here too (the photo is deleted from its own folder)
        options['viewAll'] = true
        delete options['onCopyToFolder']
        const items = rows.map(row => this.slideDataFromRow(row))
        const lightbox = await lightboxOpen(null, (lightbox, pswp) =>
            registerViewerUi(lightbox, pswp, this.ui, options), items)
        if (token !== this._lightboxToken || !lightbox) {
            try { if (lightbox) lightbox.destroy() } catch (err) {}
            return
        }
        this.lightbox = lightbox
        let start = 0
        if (startHash) {
            const index = rows.findIndex(
                row => (row['hash'] || '') == startHash)
            if (index >= 0)
                start = index
        }
        lightbox.loadAndOpen(start)
    }

    // 11.24: a row of /api/folder/all-photos as a slide of the viewer:
    // the same fields the tile of the page gives the viewer
    slideDataFromRow(row) {
        const tagsText = (row['tags'] || []).map(t => '#' + t).join(' ')
        return {
            'src': priorityUrl(row['preview'] || row['url'] || ''),
            'width': row['width'] ? row['width'] : 0,
            'height': row['height'] ? row['height'] : 0,
            'msrc': row['thumb'] || '',
            'caption': row['description'] || '',
            'pswpTags': tagsText,
            'photoName': row['name'] || '',
            'photoOrig': row['origName'] || '',
            'pswpMeta': row['hasMeta'] ? '1' : '',
            'pswpDate': row['dateTaken'] || '',
            'pswpCamera': cameraLabel(row['cameraMake'],
                                      row['cameraModel']),
            'photoOriginal': row['url'] || '',
            'photoBytes': row['size'] ? row['size'] : 0,
            'photoCanEdit': !!row['canEdit'],
            'photoCanDelete': !!row['canDelete'],
            // 11.25: the hash of the slide: the bin finds the photo that
            // takes its place after the deletion
            'photoHash': row['hash'] || '',
            'blobUrl': row['blobUrl'] || '',
            'folderPath': row['folderPath'] || ''}
    }

    // 11.12: the full address of this photo in this folder: whoever gets
    // it opens the folder with the viewer on that very photo and goes on
    // looking at its neighbours; not logged in - the login comes first
    // and returns to this address. 11.24: the folder of the photo is
    // given by the "view all" mode (the photos of other folders)
    slideLinkUrl(hash, path=null) {
        const hashPath = mklink('folder', {
            'path': (path === null || path === undefined) ?
                (this.path || '') : path,
            'photo': hash})
        // 11.13: the public name of the site (common.js sitePageBase)
        return sitePageBase() + hashPath
    }

    // 11.3.2: the pencil of the viewer opens the card of the photo on
    // the screen; "Отмена" closes it and the viewer stays on that photo,
    // saving updates the caption and the tile of the page
    async openSlideCard(data) {
        const hash = String(data['hash'] || '')
        if (!hash)
            return
        await this.ui.photoCard.open({
            'hash': hash,
            'name': data['photoName'] || '',
            'preview': data['preview'] || '',
            'description': data['caption'] || '',
            'tags': data['tags'] || []},
            (saved) => this.onSlideCardSaved(saved),
            {'path': data['folderPath'] || this.path || '',
             'linkName': data['photoName'] || ''},
            (oldHash, resp) => this.onSlideCardRotated(oldHash, resp))
    }

    // 11.23: the photo was turned in the card: the slide on the screen
    // and the tiles of the page show the turned file (the blob got a
    // new name, the old one is gone)
    onSlideCardRotated(oldHash, resp) {
        this.applyPhotoRotated(oldHash, resp)
        if (this.lightbox && this.lightbox.pswp)
            applyViewerRotated(this.lightbox.pswp, oldHash, resp)
    }

    // 11.23: the rows of the page and the tiles of the folder follow the
    // turned photo: new hash, preview, thumb, sizes
    applyPhotoRotated(oldHash, resp) {
        const rows = (this.folder ? (this.folder['photos'] || []) : [])
        for (let row of rows) {
            if (row['hash'] != oldHash)
                continue
            row['hash'] = resp['hash']
            if (resp['preview'])
                row['preview'] = resp['preview']
            if (resp['thumb'])
                row['thumb'] = resp['thumb']
            if (resp['url'])
                row['url'] = resp['url']
            if (resp['blobUrl'])
                row['blobUrl'] = resp['blobUrl']
            if (resp['width'])
                row['width'] = resp['width']
            if (resp['height'])
                row['height'] = resp['height']
        }
        const tiles = document.querySelectorAll('.photo_link')
        for (let link of tiles) {
            const tileHash = mediaHashOfUrl(link.dataset.photoOriginal)
            if (!tileHash || tileHash != oldHash)
                continue
            if (resp['preview'])
                link.href = resp['preview']
            if (resp['url'])
                link.dataset.photoOriginal = resp['url']
            if (resp['blobUrl'])
                link.dataset.photoBlob = resp['blobUrl']
            if (resp['width'])
                link.dataset.pswpWidth = resp['width']
            if (resp['height'])
                link.dataset.pswpHeight = resp['height']
            const img = link.querySelector('img')
            if (img && resp['thumb']) {
                img.dataset.thumb = resp['thumb']
                img.src = resp['thumb']
            }
        }
        const editTiles = document.querySelectorAll('.photo_tile[data-hash]')
        for (let tile of editTiles) {
            if (tile.dataset.hash != oldHash)
                continue
            tile.dataset.hash = resp['hash']
            if (resp['preview'])
                tile.dataset.preview = resp['preview']
            if (resp['url'])
                tile.dataset.original = resp['url']
            const pencil = tile.querySelector('.photo_edit')
            if (pencil)
                pencil.dataset.hash = resp['hash']
            const img = tile.querySelector('img')
            if (img && resp['thumb']) {
                img.dataset.thumb = resp['thumb']
                img.src = resp['thumb']
            }
        }
    }

    // 11.17: the "copy into another folder" button of the viewer: the
    // folder picker opens above the viewer; after "Выбрать" the photo is
    // added to that folder too, the picker closes and the viewer stays on
    // the same photo
    async copySlidePhoto(data) {
        const linkName = String((data && data['photoName']) || '')
        if (!linkName)
            return
        if (!this.folderPicker)
            this.folderPicker = new FolderPicker(this.ui)
        const picker = this.folderPicker
        const pending = picker.open({
            'title': 'Скопировать в папку...',
            'selectedPath': this.path || '',
            'rootSelectable': false,
            'overModal': true})
        // 11.17: the keys and the focus stay with the picker: the viewer
        // under it would flip the photos and close on Escape
        const release = holdViewerInput(() => picker.finish(null))
        const target = await pending
        release()
        if (!target)
            return
        const source = this.path || ''
        if (target['path'] === source) {
            notify('Фотография уже в этой папке')
            return
        }
        try {
            await this.ui.requestPost('/api/folder/photos/copy', {
                'path': source,
                'targetPath': target['path'],
                'linkNames': [linkName]})
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            notify('Не удалось скопировать: ' + (err.message || err))
            return
        }
        notify(sprintf('Фотография скопирована в папку «%s»',
                       target['displayPath'] || target['name'] ||
                       target['path']))
    }

    // 11.9: the card of a photo of the viewer was saved: the caption of
    // the viewer and the tile of the page show the new values
    onSlideCardSaved(saved) {
        const info = {
            'caption': saved['description'] || '',
            'tags': saved['tags'] || []}
        this.applyPhotoMeta(saved['hash'], info)
        if (this.lightbox && this.lightbox.pswp)
            applyViewerMeta(this.lightbox.pswp, saved['hash'], info)
    }

    // The rows of the page and the tiles of the folder get the new
    // description and tags (no page reload while the viewer is open)
    applyPhotoMeta(hash, info) {
        const rows = (this.folder ? (this.folder['photos'] || []) : [])
        for (let row of rows) {
            if (row['hash'] != hash)
                continue
            row['description'] = info['caption']
            row['tags'] = info['tags']
        }
        const tiles = document.querySelectorAll('.photo_link')
        for (let link of tiles) {
            const tileHash = mediaHashOfUrl(link.dataset.photoOriginal)
            if (!tileHash || tileHash != hash)
                continue
            link.dataset.pswpCaption = info['caption']
            link.dataset.pswpTags = (info['tags'] || []).map(
                t => '#' + t).join(' ')
        }
    }

    // 11.3.2: the bin of the viewer: the photo of its author (and of the
    // administrator) is deleted from the folder, the gallery is drawn
    // again and the viewer opens the photo that took its place
    async deleteSlidePhoto(data) {
        const linkName = data['photoName'] || ''
        if (!linkName)
            return
        if (!confirm(sprintf('Удалить фотографию «%s»?', linkName)))
            return
        const pswp = this.lightbox ? this.lightbox.pswp : null
        const index = pswp ? pswp.currIndex : 0
        const total = pswp ? pswp.getNumItems() : 1
        try {
            await this.ui.requestPost('/api/folder/photo/delete', {
                'path': this.path, 'linkName': linkName})
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            alert(err.message || err)
            return
        }
        // 11.3.2: the viewer goes on to the next photo: the page is
        // drawn again without the deleted tile, the viewer opens the
        // photo that took its place (or the last one, or nothing)
        let nextIndex = (index < total - 1) ? index : index - 1
        if (nextIndex < 0)
            nextIndex = null
        this.pendingOpenIndex = nextIndex
        this.stopLightbox()
        await this.ui.render()
    }
}
