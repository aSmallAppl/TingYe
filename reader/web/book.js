import { makeBook } from './foliate/view.js'
import { Overlayer } from './foliate/overlayer.js'

export const sample = () =>
    new File(
        [
            [
                'The Last Ferry',
                'By the time I reached the harbour, the rain had stopped. A thin line of amber light lay between the sea and the sky, and the gulls were settling on the roof of the ticket office.',
                '“Well,” said the captain, folding the timetable into his pocket, “it’s unanimous. We’re staying here tonight.”',
                'There were only three of us on the pier. I had not been asked for my opinion, and neither, as far as I could tell, had the dog.',
                '“Does she always get a vote?” I asked.',
                '“She does when the weather turns.” He bent down to scratch the little dog behind her ears. “She’s been crossing this stretch of water longer than either of us.”',
                'Across the bay, the first lights of the village flickered on. I thought of the letter in my coat and the promise I had made to deliver it before dark.',
                '“There’s another way across,” the captain said at last. “If you don’t mind getting your feet wet.”',
                'I looked down at my shoes. The tide had already made the decision for me.',
            ].join('\n\n'),
        ],
        'The Last Ferry.txt',
        { type: 'text/plain' },
    )

const db = new Promise((resolve, reject) => {
    const open = indexedDB.open('tingye-english', 1)
    open.onupgradeneeded = () => open.result.createObjectStore('files')
    open.onsuccess = () => resolve(open.result)
    open.onerror = () => reject(open.error)
})
export async function fileStore(key, value) {
    const store = (await db).transaction('files', value !== undefined ? 'readwrite' : 'readonly').objectStore('files')
    return new Promise((ok, fail) => {
        const op = value !== undefined ? store.put(value, key) : store.get(key)
        store.transaction.oncomplete = () => ok(op.result)
        store.transaction.onabort = () => fail(store.transaction.error)
    })
}
const titleOf = (value) => (typeof value === 'string' ? value : Object.values(value ?? {})[0])
export async function parse(file) {
    const pdf = /\.pdf$/i.test(file?.name)
    const limit = pdf ? 256 : 80
    if (!file?.size || file.size > limit * 1024 * 1024) throw Error('请打开 ' + limit + ' MB 以内的非空文件')
    const bytes = await file.arrayBuffer()
    const id = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)), (b) =>
        b.toString(16).padStart(2, '0'),
    ).join('')
    let book
    if (pdf) {
        const { openPDF } = await import('./pdf-view.js')
        book = await openPDF(bytes)
    } else if (/\.epub$/i.test(file.name) && new Uint8Array(bytes)[0] === 80) {
        try {
            book = await makeBook(file)
        } catch {
            throw Error('无法解析这本 EPUB，请检查文件或加密限制')
        }
        if (book.rendition?.layout === 'pre-paginated') throw Error('目前只支持可重排 EPUB')
        book.transformTarget.addEventListener('load', (e) => {
            if (e.detail.isScript) e.detail.allow = false
        })
    } else if (/\.txt$/i.test(file.name)) {
        const text = new TextDecoder('utf-8').decode(bytes).trim()
        if (!text) throw Error('没有找到正文')
        book = textBook(text)
    } else throw Error('请选择 PDF、可重排 EPUB 或 UTF-8 TXT')
    if (!book.sections?.length) throw Error('书中没有可读章节')
    return {
        id,
        book,
        title: String(titleOf(book.metadata?.title) || file.name.replace(/\.[^.]+$/, '')
            .replace(/\s*\((?:z-library|z-lib|1lib)\.[^()]+\)$/i, '')).slice(0, 180),
    }
}

function textBook(text) {
    const chunks = []
    let chunk = []
    let length = 0
    for (const line of text
        .split(/\r?\n/)
        .map((x) => x.trim())
        .filter(Boolean)) {
        if (length > 24000 || (length > 1000 && /^chapter\s+/i.test(line))) {
            chunks.push(chunk)
            chunk = []
            length = 0
        }
        chunk.push(line)
        length += line.length
    }
    chunks.push(chunk)
    const sections = chunks.map((lines, index) => {
        let url
        return {
            id: String(index),
            size: lines.join('').length,
            createDocument() {
                const doc = document.implementation.createHTMLDocument('')
                doc.body.textContent = lines.join(' ')
                return doc
            },
            load() {
                if (!url) {
                    const body = document.createElement('div')
                    for (const [n, line] of lines.entries()) {
                        const el = document.createElement(n === 0 && line.length < 65 ? 'h1' : 'p')
                        el.textContent = line
                        body.append(el)
                    }
                    url = URL.createObjectURL(
                        new Blob(['<!doctype html><meta charset="utf-8"><body>', body.innerHTML], {
                            type: 'text/html',
                        }),
                    )
                }
                return url
            },
            unload() {
                if (url) URL.revokeObjectURL(url)
                url = null
            },
        }
    })
    return {
        sections,
        metadata: { language: 'en' },
        toc: chunks.map((lines, i) => ({ href: String(i), label: lines[0].slice(0, 55) })),
        splitTOCHref: (href) => [href],
        getTOCFragment: () => null,
        resolveHref: (href) => ({ index: Number(href) }),
        destroy: () => sections.forEach((s) => s.unload()),
    }
}

export function style(view, prefs) {
    const vars = getComputedStyle(document.documentElement)
    const color = (k) => vars.getPropertyValue('--' + k).trim()
    const family = prefs.family === 'sans' ? '"Segoe UI", sans-serif' : 'Georgia, "Times New Roman", serif'
    view.renderer.setStyles(`
        body, html { background:${color('paper')} !important;color:${color('ink')} !important;
                     font-family:${family} !important;font-size:${prefs.size}px !important; }
        p,li,div,span,blockquote {font-family:inherit !important;color:inherit !important;line-height:${prefs.line} !important}
        p {font-size:1rem !important;text-indent:0!important;margin:0 0 .85em!important;text-align:left!important}
        h1,h2 {font-weight:400!important;line-height:1.22!important;margin:0 0 .72em!important;font-family:Georgia,serif!important}
        h1 {font-size:1.94rem!important;letter-spacing:-.025em}
        a{color:${color('accent')} !important}
        ::selection{background:#edc78580}
        :root, :root body, :root body * {cursor:default !important}
        :root body a[href], :root body a[href] * {cursor:pointer !important}
        :root[data-tingye-selecting], :root[data-tingye-selecting] body,
        :root[data-tingye-selecting] body * {cursor:text !important}
        ::highlight(study-known){color:${color('word-known')}}
        ::highlight(study-studying){color:${color('word-studying')}}
        ::highlight(study-other){color:${color('word-other')}}
        ::highlight(focus){background-color:#eeb24d60}
        ::highlight(tap){background-color:#ffca73;color:#322717}
    `)
}

export function focus(doc, range, clicked = false) {
    const { CSS, Highlight } = doc.defaultView
    if (!CSS.highlights) return
    CSS.highlights.set('focus', new Highlight(range))
    CSS.highlights.delete('tap')
    if (clicked && range.toString().length <= 120) {
        const tap = new Highlight(range)
        tap.priority = 1
        CSS.highlights.set('tap', tap)
        setTimeout(() => {
            if (CSS.highlights.get('tap') === tap) CSS.highlights.delete('tap')
        }, 230)
    }
}

export function wordRange(doc, event) {
    const caret = doc.caretPositionFromPoint?.(event.clientX, event.clientY)
    const text = caret?.offsetNode
    if (text?.nodeType !== 3) return
    for (const m of text.data.matchAll(/[a-zA-Z]+(?:[-’'][a-zA-Z]+)*/g)) {
        if (m.index <= caret.offset && m.index + m[0].length >= caret.offset) {
            const r = doc.createRange()
            r.setStart(text, m.index)
            r.setEnd(text, m.index + m[0].length)
            if (
                [...r.getClientRects()].some(
                    (b) =>
                        event.clientX >= b.left - 1 &&
                        event.clientX <= b.right + 1 &&
                        event.clientY >= b.top &&
                        event.clientY <= b.bottom,
                )
            )
                return r
        }
    }
}

// Context stays in this section. Keep the original DOM range for navigation.
export function extract(view, doc, index, r) {
    const copy = r.cloneContents()
    for (const el of copy.querySelectorAll('p,li,h1,h2,h3,h4,blockquote,div,br')) el.after('\n')
    const quote = copy.textContent.replace(/\n{3,}/g, '\n\n').trim()
    if (!quote || quote.length > 2400) throw Error('请选取 1 至 2400 个字符')
    const block = (node) =>
        (node.nodeType === 1 ? node : node.parentElement).closest('p,li,h1,h2,h3,h4,blockquote,div') ??
        doc.body
    const first = block(r.startContainer),
        last = block(r.endContainer)
    const before = doc.createRange(),
        after = doc.createRange()
    before.setStart(first, 0)
    before.setEnd(r.startContainer, r.startOffset)
    after.setStart(r.endContainer, r.endOffset)
    after.setEnd(last, last.childNodes.length)
    const left = before.toString(),
        a = left.slice(-1300),
        b = after.toString().slice(0, 650)
    const blockStart = before.cloneRange()
    blockStart.collapse(true)
    const lead = left.split(/(?<=[.?!][”’"]?)\s+/).at(-1)
    const prefix = lead.slice(-500)
    const suffix = /[.?!][”’"]?$/.test(quote) ? '' : b.split(/(?<=[.?!][”’"]?)\s+/)[0].slice(0, 500)
    let prev = a.slice(0, a.length - prefix.length)
    for (let p = first.previousElementSibling, n = 0; p && n < 2; p = p.previousElementSibling, n++)
        prev = p.textContent.slice(-1200) + '\n' + prev
    const sentence =
        quote.length <= 120 && /^[a-zA-Z’' -]+$/.test(quote) ? (prefix + quote + suffix).trim() : quote
    if (sentence === quote && prefix) prev += prefix
    return {
        quote,
        sentence,
        // Equal text can occur twice, even within one paragraph.
        sentenceKey: JSON.stringify([view.getCFI(index, blockStart), left.length - lead.length, sentence]),
        prior: prev.trim().slice(-Math.min(1200, 4198 - sentence.length)),
        cfi: view.getCFI(index, r),
        doc,
        index,
        r,
    }
}

// Keep native text selection and the mouseup lookup independent of the cursor.
function wireReadingCursor(doc) {
    const root = doc.documentElement
    let press
    function reset() {
        press = null
        root.removeAttribute('data-tingye-selecting')
    }
    function update() {
        if (press?.moved && doc.getSelection()?.type === 'Range') {
            root.setAttribute('data-tingye-selecting', '')
            press.selecting = true
        }
    }
    doc.addEventListener('pointerdown', e => {
        if (e.pointerType !== 'mouse' || e.button !== 0) return
        reset()
        if (!e.target.closest('a[href]')) press = { x: e.clientX, y: e.clientY }
    })
    doc.addEventListener('pointermove', e => {
        if (!press || e.pointerType !== 'mouse') return
        if (!(e.buttons & 1)) return reset()
        if (press.moved || Math.hypot(e.clientX - press.x, e.clientY - press.y) < 3) return
        press.moved = true
        update()
    })
    doc.addEventListener('selectionchange', () => {
        if (press && !press.selecting) update()
    })
    doc.addEventListener('pointerup', reset)
    doc.addEventListener('pointercancel', reset)
    doc.addEventListener('dragstart', reset)
    doc.defaultView.addEventListener('blur', reset)
}

export function wire(view, onSelect, onKey, onPage, marks, fail) {
    let lastWheel = -Infinity
    function turn(e) {
        if (e.ctrlKey || e.shiftKey || Math.abs(e.deltaY) < 5) return
        e.preventDefault()
        const now = performance.now()
        if (now - lastWheel > 320) (e.deltaY > 0 ? view.next() : view.prev()).catch(() => fail('无法翻页'))
        lastWheel = now
    }
    view.addEventListener('wheel', turn, { passive: false })
    view.addEventListener('external-link', (e) => e.preventDefault())
    view.addEventListener('relocate', (e) => onPage(e.detail))
    view.addEventListener('draw-annotation', ({ detail }) =>
        detail.draw(Overlayer.highlight, { color: '#daa033' }),
    )
    view.addEventListener('create-overlay', () =>
        queueMicrotask(() =>
            marks().forEach((cfi) =>
                view.addAnnotation({ value: cfi }).catch(() => fail('有一处高亮无法恢复')),
            ),
        ),
    )
    view.addEventListener('load', ({ detail: { doc, index } }) => {
        wireReadingCursor(doc)
        doc.addEventListener('keydown', onKey)
        doc.addEventListener('wheel', turn, { passive: false })
        doc.addEventListener('mouseup', (e) => {
            if (e.button !== 0 || e.target.closest('a')) return
            const s = doc.getSelection()
            const r = s && !s.isCollapsed ? s.getRangeAt(0).cloneRange() : wordRange(doc, e)
            if (!r) return
            try {
                onSelect(extract(view, doc, index, r))
            } catch (err) {
                fail(err.message)
            }
        })
    })
}
