import { Ui } from './Ui.js'
import { TagsSuggest } from './Tags.js'
import { FolderPicker } from './FolderPicker.js'
import { layerClose, layerPush } from './NavLayers.js'

// 11.9: the privacy values of a photo
const PRIVACY_VALUES = ['public', 'private', 'superPrivate']


// 11.9: the human name of a privacy value
function privacyLabel(value) {
    if (value == 'private')
        return 'Приватный'
    if (value == 'superPrivate')
        return 'Суперприватный'
    return 'Видят все'
}


// 15.5: the tags of a field as a list ("a, b c" -> ["a", "b", "c"])
function cardTags(text) {
    const out = []
    for (let part of String(text || '').split(/[,\s]+/)) {
        const tag = part.replace(/^#+/, '').trim()
        if (tag)
            out.push(tag)
    }
    return out
}


/**
 * 11.9: the card of one photo — a modal window over the whole site.
 *
 * Shows the photo itself (about 3-4 tiles wide), its description, tags,
 * privacy (administrators only) and the folders that hold the file.
 * Opened by the pencil of a tile in the folder edit mode and by the
 * pencil of the viewer (PhotoViewer.registerEditButton); "Сохранить"
 * sends POST /api/photo/update, "Отмена" (the shading, Escape) just
 * closes the card: the viewer stays on the very same photo, the page is
 * not reloaded and the address does not change.
 *
 * The fields come from GET /api/media/<hash>/info: the card shows the
 * values it was opened with at once and fills the fresh ones when the
 * answer arrives.
 */
export class PhotoCard {
    constructor(ui) {
        this.ui = ui
        this.photo = null
        this.onSaved = null
        this.tagsSuggest = null
        // 11.9: Escape closes the card only (the viewer underneath must
        // stay on the same photo), and while the card is open the keys
        // do not reach the viewer: the listener is on the capture phase,
        // so it runs before the keyboard of PhotoSwipe
        this.keyHandler = (ev) => {
            if (!this.photo)
                return
            const picker = $$('folder_picker_overlay')
            const inside = (el) => !!(el && ev.target &&
                                      el.contains(ev.target))
            if (ev.key == 'Escape') {
                ev.preventDefault()
                ev.stopPropagation()
                if (picker) {
                    // the picker of a folder is on top: it is closed
                    // first, the card stays
                    if (this.picker)
                        this.picker.finish(null)
                    return
                }
                this.close()
                return
            }
            if (!inside($$('photo_card')) && !inside(picker))
                ev.stopPropagation()
        }
    }

    // photo: {hash, name, preview, description, tags, privacy}
    // onSaved(saved) - called after the card has saved the values
    // context: {'path': the folder the card was opened in, 'linkName':
    // the link of the photo in that folder} - when it is given the card
    // can move the photo into another folder or add it to one more
    async open(photo, onSaved=null, context=null, onRotated=null) {
        if (!photo || !photo['hash'])
            return
        this.close()
        this.photo = {
            'hash': photo['hash'],
            'name': photo['name'] || '',
            'preview': photo['preview'] || '',
            'description': photo['description'] || '',
            'tags': photo['tags'] || [],
            'privacy': photo['privacy'] || 'public'}
        this.context = (context && context['path'] !== undefined) ? {
            'path': String(context['path'] || ''),
            'linkName': String(context['linkName'] || '')} : null
        this.onSaved = onSaved
        this.onRotated = onRotated
        this.rotating = false
        this.show()
        // 24.9: Back closes the card (the viewer under it stays)
        layerPush('photoCard', () => this.close(true))
        document.addEventListener('keydown', this.keyHandler, true)
        await this.loadInfo()
    }

    show() {
        const photo = this.photo
        const tpl = this.ui.tplOpen('w_photo_card.html')
        tpl.assign(null)
        tpl.assign('photo_card', {
            'name': escapeHtml(photo['name']),
            'preview': escapeHtml(photo['preview']),
            'description': escapeHtml(photo['description']),
            'tags_text': escapeHtml((photo['tags'] || []).join(', ')),
            'folders_html': ''})
        const isAdmin = !!(this.ui.userInfo && this.ui.userInfo['isAdmin'])
        if (isAdmin) {
            tpl.assign('privacy_field')
            for (let value of PRIVACY_VALUES) {
                tpl.assign('privacy_option', {
                    'value': escapeHtml(value),
                    'selected': value == photo['privacy'] ?
                        ' selected' : '',
                    'title': escapeHtml(privacyLabel(value))})
            }
        }
        if (this.context && this.context['linkName'])
            tpl.assign('folders_actions')
        const holder = document.createElement('div')
        holder.innerHTML = tpl.result()
        const el = holder.firstElementChild
        if (!el)
            return
        document.body.appendChild(el)
        // 11.9: the card is shown above the viewer, and the viewer traps
        // the keyboard focus and the keys (PhotoSwipe): without these
        // two guards the fields of the card take no input at all - the
        // focus jumps back to the viewer on the first keystroke
        el.addEventListener('focusin', (e) => e.stopPropagation(), true)
        el.addEventListener('keydown', (e) => e.stopPropagation())
        if (isAdmin) {
            // the select shows the value of the photo once it exists
            const privEl = $$('photo_card_privacy')
            if (privEl)
                privEl.value = photo['privacy']
        }
        this.tagsSuggest = new TagsSuggest(this.ui, 'photo_card_tags',
                                           'photo_card_tags_hint')
    }

    // The fresh values of the photo: description, tags, privacy, folders
    async loadInfo() {
        const photo = this.photo
        if (!photo)
            return
        let info = null
        try {
            info = await this.ui.requestGet(
                '/api/media/' + encodeURIComponent(photo['hash']) + '/info')
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            this.errorShow(err.message || err)
            return
        }
        if (!this.photo || this.photo['hash'] != photo['hash'])
            return
        photo['description'] = info['description'] || ''
        photo['tags'] = info['tags'] || []
        photo['privacy'] = info['privacy'] || 'public'
        const descEl = $$('photo_card_description')
        if (descEl)
            descEl.value = photo['description']
        const tagsEl = $$('photo_card_tags')
        if (tagsEl)
            tagsEl.value = (photo['tags'] || []).join(', ')
        const privEl = $$('photo_card_privacy')
        if (privEl)
            privEl.value = photo['privacy']
        const foldersEl = $$('photo_card_folders')
        if (foldersEl)
            foldersEl.innerHTML = this.foldersHtml(info['folders'] || [])
        if (info['name']) {
            photo['name'] = info['name']
            const titleEl = $$('photo_card_title')
            if (titleEl)
                titleEl.textContent = info['name']
        }
    }

    foldersHtml(folders) {
        const tpl = this.ui.tplOpen('w_photo_folders.html')
        tpl.assign(null)
        if (!folders.length) {
            tpl.assign('folders_empty')
        } else {
            tpl.assign('folders')
            for (let path of folders) {
                tpl.assign('folder', {
                    'display': escapeHtml(path ? '/ ' + path : '/')})
            }
        }
        return tpl.result()
    }

    errorShow(text) {
        const el = $$('photo_card_error')
        if (!el)
            return
        el.innerHTML = text ? escapeHtml(text) : ''
        el.className = text ? 'error_msg visible' : 'error_msg'
    }

    // The card is closed: the page and the viewer stay as they were
    // fromHistory: the card is closed by the Back button of the browser
    // (the history state is already gone, no history.back() is needed)
    close(fromHistory=false) {
        document.removeEventListener('keydown', this.keyHandler, true)
        const wasOpen = !!this.photo
        this.photo = null
        this.onSaved = null
        this.onRotated = null
        this.rotating = false
        this.context = null
        this.tagsSuggest = null
        const el = $$('photo_card')
        if (el && el.parentNode)
            el.parentNode.removeChild(el)
        if (wasOpen && !fromHistory)
            layerClose('photoCard')
    }

    // 11.9: "Перенести в папку…" - the photo leaves this folder
    onMoveClick() {
        return this.transferToFolder(true)
    }

    // 11.9: "Добавить в папку…" - one more folder gets the same photo
    onCopyClick() {
        return this.transferToFolder(false)
    }

    // Moves or copies the photo of the card into the folder chosen in
    // the picker (the same API as the "Перенести"/"Скопировать" of the
    // folder edit mode)
    async transferToFolder(move) {
        const photo = this.photo
        const context = this.context
        if (!photo || !context || !context['linkName'])
            return
        this.errorShow('')
        if (!this.picker)
            this.picker = new FolderPicker(this.ui)
        const pending = this.picker.open({
            'title': move ? 'Перенести в папку...' :
                            'Добавить в папку...',
            'selectedPath': context['path'],
            'rootSelectable': false,
            'overModal': true})
        // 11.9: the keys typed in the picker do not reach the viewer
        // under the card (its shortcuts would flip the photo)
        const overlay = $$('folder_picker_overlay')
        if (overlay)
            overlay.addEventListener('keydown', (ev) => ev.stopPropagation())
        const target = await pending
        if (!target || target['path'] === context['path'])
            return
        const url = move ? '/api/folder/photos/move' :
                           '/api/folder/photos/copy'
        let resp = null
        try {
            resp = await this.ui.requestPost(url, {
                'path': context['path'],
                'targetPath': target['path'],
                'linkNames': [context['linkName']]})
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            this.errorShow(err.message || err)
            return
        }
        const folderLabel = target['displayPath'] || target['name'] ||
            target['path']
        if (move) {
            const skipped = (resp['skipped'] || []).length
            if (skipped)
                this.ui.topStatus('Фотография уже есть в этой папке')
            else
                this.ui.topStatus('Фотография перенесена в папку «' +
                                  folderLabel + '»')
            this.close()
            const [mod] = this.ui.urlParse()
            if (mod && mod.stopLightbox)
                mod.stopLightbox()
            await this.ui.render()
            return
        }
        this.ui.topStatus('Фотография добавлена в папку «' +
                          folderLabel + '»')
        await this.loadInfo()
    }

    // 11.23: "turn the photo" - the two arrows of the card. The server
    // turns the pixels of the blob (JPEG quality 100), gives the new
    // blob its own hash and moves every link onto it; the card shows
    // the turned picture at once and tells the page and the viewer
    async onRotate(direction) {
        const photo = this.photo
        if (!photo || this.rotating)
            return
        this.rotating = true
        this.errorShow('')
        let resp = null
        try {
            resp = await this.ui.requestPost('/api/photo/rotate', {
                'hash': photo['hash'], 'direction': direction})
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            this.errorShow(err.message || err)
            return
        } finally {
            this.rotating = false
        }
        if (!this.photo || !resp || !resp['hash'])
            return
        const oldHash = this.photo['hash']
        this.photo['hash'] = resp['hash']
        if (resp['preview'])
            this.photo['preview'] = resp['preview']
        const img = $$('photo_card_img')
        if (img && resp['preview'])
            img.src = resp['preview']
        if (this.onRotated)
            await this.onRotated(oldHash, resp)
    }

    async onSave() {
        const photo = this.photo
        if (!photo)
            return
        const descEl = $$('photo_card_description')
        const tagsEl = $$('photo_card_tags')
        const description = descEl ? descEl.value.trim() : ''
        const tags = tagsEl ? tagsEl.value.trim() : ''
        this.errorShow('')
        const payload = {'hash': photo['hash'],
                         'description': description,
                         'tags': tags}
        const privEl = $$('photo_card_privacy')
        if (privEl && this.ui.userInfo && this.ui.userInfo['isAdmin'])
            payload['privacy'] = privEl.value
        try {
            await this.ui.requestPost('/api/photo/update', payload)
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            this.errorShow(err.message || err)
            return
        }
        const saved = {
            'hash': photo['hash'],
            'name': photo['name'],
            'preview': photo['preview'],
            'description': description,
            'tags': cardTags(tags),
            'privacy': payload['privacy'] || photo['privacy']}
        const onSaved = this.onSaved
        this.close()
        if (onSaved)
            await onSaved(saved)
    }
}
