// 11.2: the captions of the photos and of the videos - the short lines
// with the date, the camera and who added the file. One module for the
// whole client: the caption under a tile, the caption of the viewer, the
// big photo of the edit mode and the "Information" panel all speak the
// same way.

// "2017-10-23T20:16:54" -> "23.10.2017"
export function fmtShortDate(iso) {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || ''))
    if (!m)
        return ''
    return m[3] + '.' + m[2] + '.' + m[1]
}


// 11.2: the make of the camera without the noise of the vendor: the EXIF
// make of an Olympus camera is "OLYMPUS IMAGING CORP.", of a Nikon one
// "NIKON CORPORATION" - the first word is the name of the brand. A name
// written in capitals is turned into "Olympus"; a short one (DJI, LG) is
// left as it is.
function makeLabel(make) {
    const text = String(make || '').trim()
    if (!text)
        return ''
    const word = text.split(/\s+/)[0]
    if (word.length > 3 && word == word.toUpperCase())
        return word.charAt(0) + word.slice(1).toLowerCase()
    return word
}


// 11.2: the camera as one name: "Olympus XZ-1", "Canon EOS 5D" (the
// make is not doubled when the model already starts with it)
export function cameraLabel(make, model) {
    const brand = makeLabel(make)
    const name = String(model || '').trim()
    if (!name)
        return brand
    if (!brand)
        return name
    if (name.toLowerCase().startsWith(brand.toLowerCase()))
        return name
    return brand + ' ' + name
}


// The short line of a photo or of a video (10.5, 11.2):
// "23.10.2017 · Olympus XZ-1" or "20.12.2015 · iPhone 8"
export function captionMetaText(dateIso, make, model) {
    const parts = []
    const date = fmtShortDate(dateIso)
    if (date)
        parts.push(date)
    const camera = cameraLabel(make, model)
    if (camera)
        parts.push(camera)
    return parts.join(' \u00b7 ')
}


// 11.2: the caption under a tile of a photo or of a video: the line of
// the EXIF ("23.10.2017 · Olympus XZ-1") and who added the file. The
// name of the file is not a part of the caption.
// row - a row of the API (AlbumPresenter.photoDict)
// withAuthor - False on the public page: a stranger does not need to
// know who of the family uploaded the photo
export function tileCaption(row, withAuthor=true) {
    const kind = (row && row['kind']) || 'photo'
    const dateIso = kind == 'video' ?
        ((row && row['dateRecorded']) || '') :
        ((row && row['dateTaken']) || '')
    const meta = captionMetaText(dateIso, row && row['cameraMake'],
                                 row && row['cameraModel'])
    const author = withAuthor ?
        String((row && row['createdByLogin']) || '').trim() : ''
    return {'meta': meta, 'author': author}
}


// 11.2: whether the caption of a tile has anything to say
export function tileCaptionVisible(caption) {
    return !!(caption && (caption['meta'] || caption['author']))
}


// 11.2: puts the caption of a tile into its template (the block
// "caption" of w_photo_tile.html and w_video_tile.html); returns False
// when there is nothing to say (no exif and no author)
export function assignTileCaption(tpl, row, withAuthor=true) {
    const caption = tileCaption(row, withAuthor)
    if (!tileCaptionVisible(caption))
        return false
    tpl.assign('caption', {'caption_meta': escapeHtml(caption['meta']),
                           'caption_author': escapeHtml(caption['author'])})
    return true
}
