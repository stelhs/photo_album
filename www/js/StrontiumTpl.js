/**
 * The project template engine: a template is a text with marks
 *  {name} and paired blocks <!-- START BLOCK: x --> ... <!-- END
 *  BLOCK: x -->; open a template, assign marks and blocks, take the
 *  result. The page markup lives only in www/tpl/*.html.
 */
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
        this.resultContent = srcContent;
        var matches = 0;

        var rc = this.resultContent.search(/<!--\s*START BLOCK\s*:\s*(\S+)\s*-->/);
        if (rc != -1) {
            while (matches = this.resultContent.match(/<!--\s*START BLOCK\s*:\s*(\S+)\s*-->/)) {
                const blockName = matches[1]
                const reg = new RegExp("<!--\\s+START BLOCK\\s*:\\s*" + blockName + "\\s+-->([\\s\\S]*?)<!--\\s+END BLOCK\\s*:\\s*" + blockName + "\\s+-->", "gs");
                const newContent = this.resultContent.replace(reg, '<<-' + blockName + '->>');
                if (newContent == this.resultContent)
                    throw new StrontiumTpl.Error('block "' + blockName + '": END BLOCK not found');
                this.resultContent = newContent;
            }
        }
    }

    assign(assignBlock = NaN, data = {}) {
        var matches;
        var content;

        var marks = {...this.marks, ...data};
        this.marks = marks;

        if (assignBlock) {
            let reg = new RegExp("<!--\\s+START BLOCK\\s*:\\s*" + assignBlock + "\\s+-->([\\s\\S]*?)<!--\\s+END BLOCK\\s*:\\s*" + assignBlock + "\\s+-->", "gs");
            matches = reg.exec(this.srcContent);
            content = matches[1];
        } else
            content = this.srcContent;

        while (matches = content.match(/<!--\s*START BLOCK\s*:\s*(\S+)\s*-->/)) {
            const blockName = matches[1];
            let reg = new RegExp("<!--\\s+START BLOCK\\s*:\\s*" + blockName + "\\s+-->([\\s\\S]*?)<!--\\s+END BLOCK\\s*:\\s*" + blockName + "\\s+-->", "gs");
            const newContent = content.replace(reg, '<<-' + blockName + '->>');
            if (newContent == content)
                throw new StrontiumTpl.Error('block "' + blockName + '": END BLOCK not found');
            content = newContent;

            let reg2 = new RegExp('<<-' + blockName + '->>');
            this.resultContent = this.resultContent.replace(reg2, '');
        }

        if (marks)
            for(let mark in marks)
                content = content.replaceAll('{' + mark + '}', marks[mark]);

        if (assignBlock) {
            let reg = new RegExp('<<-' + assignBlock + '->>');
            this.resultContent = this.resultContent.replace(reg, content + '<<-' + assignBlock + '->>');
        } else
            this.resultContent = content;
    }

    result() {
        this.resultContent = this.resultContent.replace(/[\\s\\S]*(<<-.*->>)[\\s\\S]*/g, "");
        this.resultContent = this.resultContent.replace(/[\\s\\S]*({\w+})[\\s\\S]*/g, "");
        return this.resultContent;
    }
}



