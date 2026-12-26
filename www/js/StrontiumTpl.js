/**
 * The project template engine: a template is a text with marks
 *  {name} and paired blocks <!-- START BLOCK: x --> ... <!-- END
 *  BLOCK: x -->; open a template, assign marks and blocks, take the
 *  result. The page markup lives only in www/tpl/*.html.
 */
// 21.3: the same template is opened and filled for every tile of a
// list (100 rows at a time): the block patterns and the parsed skeleton
// of a template are built once and then reused (a phone CPU spent most
// of a page render in the regex loop of open()).
const blockPairCache = new Map()
const blockMarkerCache = new Map()
const skeletonCache = new Map()

function blockPairRe(blockName) {
    let re = blockPairCache.get(blockName)
    if (!re) {
        re = new RegExp("<!--\\s+START BLOCK\\s*:\\s*" + blockName +
                        "\\s+-->([\\s\\S]*?)<!--\\s+END BLOCK\\s*:\\s*" +
                        blockName + "\\s+-->", "gs")
        blockPairCache.set(blockName, re)
    }
    return re
}

// A cached pattern is global (replace uses it too), so its lastIndex
// has to be reset before every exec
function blockPairSearch(blockName, text) {
    const re = blockPairRe(blockName)
    re.lastIndex = 0
    return re.exec(text)
}

function blockMarkerRe(blockName) {
    let re = blockMarkerCache.get(blockName)
    if (!re) {
        re = new RegExp('<<-' + blockName + '->>')
        blockMarkerCache.set(blockName, re)
    }
    return re
}


export class StrontiumTpl {
    static Error = class extends Error {}

    constructor(srcContent="", defMarks={}) {
        this.resultContent = '';
        this.defMarks = defMarks;
        // Marks given earlier in the same template also apply inside
        // blocks assigned later (otherwise a mark inside a block would
        // silently stay empty, for example data-path="{path}")
        this.marks = {...defMarks};
        this.open(srcContent)
    }

    open(srcContent) {
        this.srcContent = srcContent;
        const cached = skeletonCache.get(srcContent)
        if (cached !== undefined) {
            this.resultContent = cached
            return
        }
        this.resultContent = srcContent;
        var matches = 0;

        var rc = this.resultContent.search(/<!--\s*START BLOCK\s*:\s*(\S+)\s*-->/);
        if (rc != -1) {
            while (matches = this.resultContent.match(/<!--\s*START BLOCK\s*:\s*(\S+)\s*-->/)) {
                const blockName = matches[1]
                const reg = blockPairRe(blockName)
                const newContent = this.resultContent.replace(reg, '<<-' + blockName + '->>');
                if (newContent == this.resultContent)
                    throw new StrontiumTpl.Error('block "' + blockName + '": END BLOCK not found');
                this.resultContent = newContent;
            }
        }
        if (skeletonCache.size > 200)
            skeletonCache.clear()
        skeletonCache.set(srcContent, this.resultContent)
    }

    assign(assignBlock = NaN, data = {}) {
        var matches;
        var content;

        var marks = {...this.marks, ...data};
        this.marks = marks;

        if (assignBlock) {
            matches = blockPairSearch(assignBlock, this.srcContent);
            content = matches[1];
        } else
            content = this.srcContent;

        while (matches = content.match(/<!--\s*START BLOCK\s*:\s*(\S+)\s*-->/)) {
            const blockName = matches[1];
            const newContent = content.replace(blockPairRe(blockName), '<<-' + blockName + '->>');
            if (newContent == content)
                throw new StrontiumTpl.Error('block "' + blockName + '": END BLOCK not found');
            content = newContent;

            this.resultContent = this.resultContent.replace(blockMarkerRe(blockName), '');
        }

        if (marks)
            for(let mark in marks)
                content = content.replaceAll('{' + mark + '}', marks[mark]);

        if (assignBlock) {
            this.resultContent = this.resultContent.replace(
                blockMarkerRe(assignBlock), content + '<<-' + assignBlock + '->>');
        } else
            this.resultContent = content;
    }

    result() {
        this.resultContent = this.resultContent.replace(/[\\s\\S]*(<<-.*->>)[\\s\\S]*/g, "");
        this.resultContent = this.resultContent.replace(/[\\s\\S]*({\w+})[\\s\\S]*/g, "");
        return this.resultContent;
    }
}



