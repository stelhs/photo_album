import { Ui } from './Ui.js'
import { TagsSuggest } from './Tags.js'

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
        this.keyHandler = (ev) => {
            if (ev.key == 'Escape' && this.photo)
                this.close()
        }
    }

    // photo: {hash, name, preview, description, tags, privacy}
    // onSaved(saved) - called after the card has saved the values
    async open(photo, onSaved=null) {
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
        this.onSaved = onSaved
        this.show()
        document.addEventListener('keydown', this.keyHandler)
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
        const holder = document.createElement('div')
        holder.innerHTML = tpl.result()
        const el = holder.firstElementChild
        if (!el)
            return
        document.body.appendChild(el)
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
    close() {
        document.removeEventListener('keydown', this.keyHandler)
        this.photo = null
        this.onSaved = null
        this.tagsSuggest = null
        const el = $$('photo_card')
        if (el && el.parentNode)
            el.parentNode.removeChild(el)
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
