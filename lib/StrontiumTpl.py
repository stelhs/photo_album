import os
import re

from StrontiumTpl_Error import StrontiumTplError


class StrontiumTpl():
    """The template engine of the project for the server side (21.19).

    The same templates and the same API as www/js/StrontiumTpl.js (a
    template is a text with the marks {name} and the paired blocks
    <!-- START BLOCK: x --> ... <!-- END BLOCK: x -->), plus what the
    owner's PHP engine (stelhs/strontium_tpl, src/strontium_tpl.php)
    has and the JavaScript version never needed on a browser:

      * INSERT blocks - <!-- START INSERT: file.html --> ... <!-- END
        INSERT: file.html -->: the body names a template file (the
        path is relative to the template file) and the block is
        replaced by that file when the template is opened, so a page
        is put together out of parts;
      * ASSIGN blocks - <!-- START ASSIGN: name --> ... <!-- END ASSIGN:
        name --> inside the body of an INSERT block: this is the
        static assignment. The body of an ASSIGN block is given to the
        block "name" of the inserted template right when it is
        inserted: the marks <mark>value</mark> become the values of
        the marks {mark}, and the nested ASSIGN blocks fill the nested
        blocks in the same way (assign_array);
      * set_default_marks() - the marks that every assign() gets.

    The blocks, the marks and the way the result is assembled are the
    JavaScript ones: open() hides the bodies of the blocks behind the
    markers <<-name->>, assign() fills a block (it can be called many
    times: every call adds another body at the place of the block),
    the marks assigned earlier apply to the blocks assigned later, and
    result() throws away the blocks that were never assigned and the
    marks that were never filled.

    There is no compile mode of the PHP engine (it wrote PHP code into
    .compiled/): the interpretation of a template of a page is a few
    regular expressions, the engine keeps no state of its own between
    the calls and is safe for the server threads. The PHP name
    open(filename) is openFile(filename) here; open() takes the text
    of a template and also reads a file when the argument is the path
    of an existing file.
    """
    # 21.19: the markup of a block of any kind: BLOCK, INSERT, ASSIGN
    START_RE = re.compile(
        r'<!--\s*START\s+(BLOCK|INSERT|ASSIGN)\s*:\s*([\w./-]+)\s*-->')
    # the marks of a template: {name}
    MARK_RE = re.compile(r'\{(\w+)\}')
    # the mark of a static assign inside an INSERT/ASSIGN body:
    # <name>value</name>
    STATIC_MARK_RE = re.compile(r'<([\w-]+)>(.*?)</\1>', re.S)
    # the temporary marker of a block body in the result
    MARKER_RE = re.compile(r'<<-([\w./-]+)->>')

    def __init__(s, srcContent='', defMarks=None):
        """Creates the engine and opens a template, if one is given.

        Args:
            srcContent (str): the text of the template, or the path of
                a template file on the disk (then the file is read and
                its INSERT blocks are expanded, see open()).
            defMarks (dict): the marks every assign() gets when it does
                not give its own value for them ({name: value}).
        """
        s._name = 'strontiumTpl'
        s.defMarks = dict(defMarks or {})
        s.marks = dict(s.defMarks)
        s.srcContent = ''
        s.resultContent = ''
        s.basePath = ''
        s.stripCommentsFlag = False
        if srcContent:
            s.open(srcContent)

    def name(s):
        """The name of the object for the console and the log.

        Returns:
            str: "strontiumTpl".
        """
        return s._name

    # ----- opening a template -----

    def open(s, srcContent, defaultMarks=None):
        """Opens a template: its text, or the file it is stored in.

        The JavaScript name and behaviour: the argument is the text of
        a template. When the argument has no markup in it and is the
        path of an existing file, the file is opened instead (the PHP
        engine takes the file name here), so
        StrontiumTpl('www/preview.html') works in the console.

        Args:
            srcContent (str): the text of the template or the path of a
                template file.
            defaultMarks (dict or None): the default marks ({name:
                value}), or None to keep the ones that are set.
        Returns:
            dict: the blocks of the template: {name: body}.
        """
        if (srcContent and '<' not in srcContent and
                '\n' not in srcContent and os.path.isfile(srcContent)):
            return s.openFile(srcContent, defaultMarks=defaultMarks)
        return s.openBuffer(srcContent, defaultMarks=defaultMarks)

    def openFile(s, filename, defaultMarks=None):
        """Opens a template file and expands its INSERT blocks.

        Args:
            filename (str): the path of the template file.
            defaultMarks (dict or None): the default marks ({name:
                value}), or None to keep the ones that are set.
        Returns:
            dict: the blocks of the template: {name: body}.
        Raises:
            StrontiumTpl.Error: the file or a template of its INSERT
                block is not readable.
        """
        try:
            with open(filename, 'r', encoding='utf-8') as f:
                content = f.read()
        except OSError as e:
            raise StrontiumTplError('can not read the template "%s": %s' %
                                    (filename, e))
        return s.openBuffer(content, basePath=os.path.dirname(filename),
                            defaultMarks=defaultMarks)

    def openBuffer(s, content, basePath='', defaultMarks=None):
        """Opens a template from a text.

        Expands the INSERT blocks (their template files are looked up
        in basePath), then hides the bodies of the blocks behind the
        markers <<-name->>, as the JavaScript engine does: assign()
        takes the bodies from the untouched text and puts the filled
        ones at the place of the markers.

        Args:
            content (str): the text of the template.
            basePath (str): the directory for the template files of the
                INSERT blocks (the directory of the template itself).
            defaultMarks (dict or None): the default marks ({name:
                value}), or None to keep the ones that are set.
        Returns:
            dict: the blocks of the template: {name: body}.
        Raises:
            StrontiumTpl.Error: a block has no END or a template of an
                INSERT block is not found.
        """
        if defaultMarks is not None:
            s.setDefaultMarks(defaultMarks)
        s.basePath = str(basePath or '')
        text = str(content or '')
        text = s.doInsertBlocks(text, s.basePath)
        if s.stripCommentsFlag:
            text = s.stripComments(text)
        blocks = s.findBlocks('BLOCK', text)
        s.srcContent = text
        s.resultContent = s.collapseBlocks(text)
        return dict(blocks)

    def setDefaultMarks(s, data):
        """Sets the marks every assign() gets when it has no value.

        Args:
            data (dict): the marks and their values ({name: value}).
        Returns:
            None: the method changes the engine only.
        """
        s.defMarks = dict(data or {})

    # ----- assigning the data -----

    def assign(s, assignBlock=None, data=None):
        """Fills a block (or the whole template) with the data.

        StrontiumTpl.assign(block, data) of both engines: the block is
        named by assignBlock (None or '' - the template itself) and the
        marks of the block take the values of data. The call can be
        repeated for one block: every call puts another body before the
        marker, so a list of rows is a loop of assign() calls. The marks
        given to one block also apply to the blocks assigned later
        (the JavaScript behaviour: a mark of the template is visible
        inside a block).

        Args:
            assignBlock (str or None): the name of the block, or None
                (also '' and False) for the template itself.
            data (dict): the marks and their values ({name: value}); the
                values are inserted as they are, the caller escapes the
                HTML.
        Returns:
            None: the method changes the result of the template.
        Raises:
            StrontiumTpl.Error: the template has no such block, or a
                block inside it has no END.
        """
        # PHP allows assign(data) as well as assign(block, data)
        if isinstance(assignBlock, dict) and data is None:
            assignBlock, data = None, assignBlock
        data = dict(data or {})
        # the default marks are only the ones nobody has set yet: a mark
        # of the template given earlier stays as it was given
        for mark, value in s.defMarks.items():
            if mark not in s.marks:
                s.marks[mark] = value
        s.marks.update(data)
        if assignBlock:
            content = s.blockBody(str(assignBlock))
        else:
            content = s.srcContent
        # the blocks inside the body become markers, and their markers
        # are taken out of the result: a nested block is not filled at
        # the place of its parent until the parent is filled
        for name in s.findBlocks('BLOCK', content):
            content = s.collapseBlock(content, name)
            s.resultContent = s.resultContent.replace('<<-%s->>' % name, '')
        for mark, value in s.marks.items():
            content = content.replace('{%s}' % mark, str(value))
        if assignBlock:
            marker = '<<-%s->>' % assignBlock
            if marker not in s.resultContent:
                raise StrontiumTplError(
                    'block "%s" can not be assigned: its parent block '
                    'was not assigned' % assignBlock)
            s.resultContent = s.resultContent.replace(
                marker, content + marker, 1)
        else:
            s.resultContent = content

    def assign_array(s, data):
        """Fills a tree of blocks with the data of a static assign.

        The PHP assign_array(): the tree is {marks: {...}, block: [
        {name: {marks: {...}, block: [...]}}, ...]} - the shape the
        ASSIGN blocks of an INSERT block give (see preassignData). Every
        block of the tree is assigned with its marks and then filled
        with its nested blocks.

        Args:
            data (dict): the tree: the key "marks" (the marks of the
                level) and the key "block" (the list of the nested
                blocks, one {name: subtree} dict each).
        Returns:
            None: the method assigns the blocks and returns nothing.
        """
        if not isinstance(data, dict):
            return
        for row in (data.get('block') or []):
            if not isinstance(row, dict):
                continue
            for name, blockData in row.items():
                blockData = blockData or {}
                s.assign(name, blockData.get('marks') or {})
                if blockData.get('block'):
                    s.assign_array(blockData)

    def loadBlock(s, name):
        """The untouched body of a block of the template.

        Args:
            name (str): the name of the block.
        Returns:
            str: the body of the block as the template has it.
        Raises:
            StrontiumTpl.Error: the template has no such block.
        """
        return s.blockBody(str(name))

    def blocks(s):
        """The blocks of the template with their bodies.

        Returns:
            dict: {name: body} of every BLOCK of the template.
        """
        return s.findBlocks('BLOCK', s.srcContent)

    def blockNames(s):
        """The names of the blocks of the template.

        Returns:
            list: the names of the blocks, in the order of the template.
        """
        return list(s.findBlocks('BLOCK', s.srcContent).keys())

    def result(s):
        """The filled template: the text with the marks in place.

        The blocks that were never assigned and the marks that were
        never filled are thrown away (the template itself does not
        show its empty blocks).

        Returns:
            str: the result of the template.
        """
        text = s.MARKER_RE.sub('', s.resultContent)
        text = s.MARK_RE.sub('', text)
        return text

    def makeResult(s):
        """The PHP name of result().

        Returns:
            str: the result of the template.
        """
        return s.result()

    # ----- blocks and markers inside the text -----

    def blockPairRe(s, blockType, name):
        """The pattern of a paired block of the given type and name.

        Args:
            blockType (str): "BLOCK", "INSERT" or "ASSIGN".
            name (str): the name of the block.
        Returns:
            str: the regular expression of the block with its body in
                the first group.
        """
        return (r'<!--\s*START\s+' + blockType + r'\s*:\s*' +
                re.escape(name) + r'\s*-->' + r'(.*?)' +
                r'<!--\s*END\s+' + blockType + r'\s*:\s*' +
                re.escape(name) + r'\s*-->')

    def blockStartRe(s, blockType):
        """The pattern of the START tag of a block of the given type.

        Args:
            blockType (str): "BLOCK", "INSERT" or "ASSIGN".
        Returns:
            re.Pattern: the pattern: the name of the block is its first
                group.
        """
        return re.compile(r'<!--\s*START\s+' + blockType +
                          r'\s*:\s*([\w./-]+)\s*-->')

    def findBlock(s, blockType, name, text):
        """The body of one block of the text.

        Args:
            blockType (str): "BLOCK", "INSERT" or "ASSIGN".
            name (str): the name of the block.
            text (str): the text of the template.
        Returns:
            str or None: the body of the block, None when the text has
                no such block.
        """
        match = re.search(s.blockPairRe(blockType, name), text, re.S)
        if not match:
            return None
        return match.group(1)

    def blockBody(s, name):
        """The body of a block of the template, or an error.

        Args:
            name (str): the name of the block.
        Returns:
            str: the body of the block.
        Raises:
            StrontiumTpl.Error: the template has no such block.
        """
        body = s.findBlock('BLOCK', name, s.srcContent)
        if body is None:
            raise StrontiumTplError('block "%s": there is no such block' %
                                    name)
        return body

    def findBlocks(s, blockType, text):
        """Every block of the given type of the text, in order.

        The PHP find_blocks(): the block is taken out of the text as
        soon as it is found, so the scan goes forward and a block of
        another type inside it stays in the body of the outer one.

        Args:
            blockType (str): "BLOCK", "INSERT" or "ASSIGN".
            text (str): the text of the template.
        Returns:
            dict: {name: body} of the blocks, in the order of the text.
        Raises:
            StrontiumTpl.Error: a block has no matching END.
        """
        blocks = {}
        rest = str(text or '')
        pattern = s.blockStartRe(blockType)
        while True:
            match = pattern.search(rest)
            if not match:
                break
            name = match.group(1)
            body = s.findBlock(blockType, name, rest)
            if body is None:
                raise StrontiumTplError(
                    'block "%s": END %s is not found' % (name, blockType))
            blocks[name] = body
            rest = s.replaceBlock(blockType, rest, name, '')
        return blocks

    def replaceBlock(s, blockType, text, name, replace):
        """Replaces the body of a block of the text with some text.

        Args:
            blockType (str): "BLOCK", "INSERT" or "ASSIGN".
            text (str): the text of the template.
            name (str): the name of the block.
            replace (str): the text to put in place of the block.
        Returns:
            str: the text with the block replaced.
        """
        return re.sub(s.blockPairRe(blockType, name),
                      lambda match: replace, text, count=1, flags=re.S)

    def collapseBlock(s, text, name):
        """Hides the body of a block behind the marker <<-name->>.

        Args:
            text (str): the text of the template.
            name (str): the name of the block.
        Returns:
            str: the text with the block replaced by its marker.
        Raises:
            StrontiumTpl.Error: the block has no matching END.
        """
        if s.findBlock('BLOCK', name, text) is None:
            raise StrontiumTplError(
                'block "%s": END BLOCK is not found' % name)
        return s.replaceBlock('BLOCK', text, name, '<<-%s->>' % name)

    def collapseBlocks(s, text):
        """Hides the bodies of every block of the text behind markers.

        Args:
            text (str): the text of the template.
        Returns:
            str: the skeleton of the template: the blocks are the
                markers <<-name->>.
        Raises:
            StrontiumTpl.Error: a block has no matching END.
        """
        rest = str(text or '')
        pattern = s.blockStartRe('BLOCK')
        while True:
            match = pattern.search(rest)
            if not match:
                break
            rest = s.collapseBlock(rest, match.group(1))
        return rest

    # ----- INSERT blocks and the static assign (ASSIGN) -----

    def preassignData(s, content):
        """The tree of the static assign of an INSERT block body.

        The PHP get_preassign_data(): the marks <mark>value</mark> of
        the body and the ASSIGN blocks inside it, each with its own
        marks and nested ASSIGN blocks.

        Args:
            content (str): the body of an INSERT block.
        Returns:
            dict: the tree: {marks: {...}, block: [{name: {...}}, ...]}
        """
        data = {'marks': s.staticMarks(content)}
        rows = []
        for name, body in s.findBlocks('ASSIGN', content).items():
            rows.append({name: s.preassignData(body)})
        if rows:
            data['block'] = rows
        return data

    def staticMarks(s, content):
        """The static marks <name>value</name> of a template body.

        The body of an ASSIGN block (or the whole body of an INSERT
        block) gives the values of the marks of the inserted template:
        every <name> ... </name> pair is the value of the mark {name}.

        Args:
            content (str): the body of an INSERT or ASSIGN block.
        Returns:
            dict: {name: value} of the static marks.
        """
        text = str(content or '')
        # the ASSIGN blocks are data of their own blocks, not marks
        rows = s.findBlocks('ASSIGN', text)
        for name in rows:
            text = s.replaceBlock('ASSIGN', text, name, '')
        marks = {}
        for match in s.STATIC_MARK_RE.finditer(text):
            marks[match.group(1)] = match.group(2).strip()
        return marks

    def doInsertBlocks(s, content, basePath, parentFile=''):
        """Expands every INSERT block of the text with its template.

        Args:
            content (str): the text of the template.
            basePath (str): the directory for the template files.
            parentFile (str): the file of the template the INSERT block
                is in (for the text of the error).
        Returns:
            str: the text with the INSERT blocks expanded.
        Raises:
            StrontiumTpl.Error: a template file of an INSERT block is
                not found or the block has no END.
        """
        text = str(content or '')
        basePath = str(basePath or '')
        inserts = s.findBlocks('INSERT', text)
        for name, body in inserts.items():
            path = os.path.join(basePath, name)
            if not os.path.isfile(path):
                raise StrontiumTplError(
                    'can not find the template "%s" of the INSERT block '
                    '(the parent template is "%s")' %
                    (path, parentFile or 'the main template'))
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    inserted = f.read()
            except OSError as e:
                raise StrontiumTplError('can not read the template "%s": %s'
                                        % (path, e))
            if s.stripCommentsFlag:
                inserted = s.stripComments(inserted)
            preassigned = s.preassignTemplate(inserted, body,
                                              os.path.dirname(path))
            preassigned = s.doInsertBlocks(preassigned,
                                           os.path.dirname(path), name)
            text = s.replaceBlock('INSERT', text, name, preassigned)
        return text

    def preassignTemplate(s, inserted, body, basePath):
        """Fills the inserted template with the static ASSIGN data.

        The PHP do_insert_blocks(): the inserted template is opened as
        a template of its own, its marks and its blocks take the values
        of the ASSIGN blocks of the INSERT block, and then its blocks
        are put back as blocks: the caller may assign them later.

        Args:
            inserted (str): the text of the inserted template.
            body (str): the body of the INSERT block (the marks and the
                ASSIGN blocks).
            basePath (str): the directory of the inserted template.
        Returns:
            str: the template with the static assign in place and its
                blocks still open for assign().
        """
        data = s.preassignData(body)
        inner = StrontiumTpl()
        inner.stripCommentsFlag = s.stripCommentsFlag
        inner.openBuffer(inserted, basePath=basePath)
        inner.assign(None, data.get('marks') or {})
        inner.assign_array(data)
        text = inner.resultContent
        for name in s.MARKER_RE.findall(text):
            source = inner.findBlock('BLOCK', name, inner.srcContent)
            if source is None:
                continue
            text = text.replace('<<-%s->>' % name,
                                '<!-- START BLOCK : %s -->%s'
                                '<!-- END BLOCK : %s -->' % (name, source,
                                                             name))
        return text

    # ----- comments of the template (the PHP strip_comments) -----

    def stripComments(s, text):
        """Removes the // and /* */ comments of a template text.

        The PHP strip_comments(): the comments are removed only when
        they are outside the quotes, so the "http://" of a link stays.
        The engine does not do it by default: the JavaScript one never
        removed comments, and a template of a page has the HTML
        comments the browsers expect.

        Args:
            text (str): the text of the template.
        Returns:
            str: the text without the comments.
        """
        text = str(text or '')
        result = []
        i = 0
        length = len(text)
        quote = ''
        while i < length:
            char = text[i]
            if quote:
                result.append(char)
                if char == quote and (i == 0 or text[i - 1] != '\\'):
                    quote = ''
                i += 1
                continue
            if char in ('"', "'"):
                quote = char
                result.append(char)
                i += 1
                continue
            if text.startswith('//', i):
                end = text.find('\n', i)
                if end == -1:
                    break
                i = end
                continue
            if text.startswith('/*', i):
                end = text.find('*/', i + 2)
                if end == -1:
                    break
                i = end + 2
                continue
            result.append(char)
            i += 1
        return ''.join(result)

    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())


# StrontiumTpl.Error is the name of the error in the JavaScript engine
StrontiumTpl.Error = StrontiumTplError


def tplGetBlocks(filename):
    """The blocks of a template file (the PHP tpl_get_blocks()).

    Args:
        filename (str): the path of the template file.
    Returns:
        dict: {name: body} of the blocks of the template.
    """
    return StrontiumTpl().openFile(filename)


def tplAssign(tplContent, data):
    """A template text filled with the data (the PHP tpl_assign()).

    Args:
        tplContent (str): the text of the template.
        data (dict): the marks and their values ({name: value}).
    Returns:
        str: the filled template.
    """
    tpl = StrontiumTpl()
    tpl.openBuffer(tplContent)
    tpl.assign(None, data)
    return tpl.result()
