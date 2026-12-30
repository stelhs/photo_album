import { applyViewerMeta, holdViewerInput, mediaHashOfUrl, notify }
    from './PhotoViewer.js'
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
            'photoLink': (hash) => this.slideLinkUrl(hash)}
    }

    // 11.12: the full address of this photo in this folder: whoever gets
    // it opens the folder with the viewer on that very photo and goes on
    // looking at its neighbours; not logged in - the login comes first
    // and returns to this address
    slideLinkUrl(hash) {
        const hashPath = mklink('folder', {'path': this.path || '',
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
            {'path': this.path || '',
             'linkName': data['photoName'] || ''})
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
