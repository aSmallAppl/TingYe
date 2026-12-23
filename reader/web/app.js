import { createShell } from './shell.js'
import { chatModel } from './chat-model.js'
import { createShelf } from './shelf.js'
import { createCenter } from './center.js'
import { previewPage, readingGroup, colorsOn, setColors } from './material.js'
import { sample, parse, fileStore, wire, style, focus, extract } from './book.js'
import { autoSense, renderDictionary, stopDictionary } from './dictionary.js'
if (!window.__TAURI_INTERNALS__ && location.hash) {
    sessionStorage.keyReader = location.hash.slice(1)
    history.replaceState(null, '', location.pathname)
}
const $ = (id) => document.getElementById(id)
const icons = {
    focus: 'M3 9V4h5m8 0h5v5m0 6v5h-5M8 20H3v-5',
    books: 'M4 4v16M8 4v16M12 5l5-1 4 15-5 1z',
    list: 'M3 6h2m4 0h12M3 12h2m4 0h12M3 18h2m4 0h12',
    bookmark: 'M6 4Q6 3 7 3H17Q18 3 18 4V21L12 17 6 21Z',
    panel: 'M3 4H21V20H3ZM14 4V20',
    left: 'M15 5L8 12 15 19',
    right: 'M9 5L16 12 9 19',
    close: 'M6 6L18 18M18 6L6 18',
    sound: 'M3 9H7L12 5V19L7 15H3ZM16 8Q20 12 16 16M19 5Q26 12 19 19',
    plus: 'M5 12H19M12 5V19',
    send: 'M3 4L22 12 3 20 6 12ZM6 12H21',
}
for (const el of document.querySelectorAll('[data-icon]')) {
    el.insertAdjacentHTML(
        'afterbegin',
        '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="' +
            icons[el.dataset.icon] +
            '"/></svg>',
    )
}
const elem = (tag, text, cls = '') => {
    const e = document.createElement(tag)
    e.className = cls
    e.textContent = text
    return e
}
function button(text, fn, cls = '') {
    const b = elem('button', text, cls)
    b.onclick = () => guard(fn)
    return b
}
// Give immediate feedback even while the native bridge is fetching the clip.
function audioCue(event) {
    const el = event.target.closest('button.audio-cue:enabled')
    if (!el || event.button !== 0) return
    const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches
    el.cue?.cancel()
    el.cue = el.animate([
        { transform: reduced ? 'none' : 'scale(.94)', backgroundColor: 'var(--accent)',
          color: 'var(--ui)', boxShadow: '0 0 0 2px color-mix(in srgb, var(--accent) 30%, transparent)' },
        { transform: 'none', boxShadow: '0 0 0 5px transparent' },
    ], { duration: 340, easing: 'ease-out' })
}
document.addEventListener('pointerdown', audioCue)
document.addEventListener('click', (e) => { if (!e.detail) audioCue(e) })
const shelf = JSON.parse(localStorage.shelf || '{}')
const prefs = {
    size: 22,
    line: 1.7,
    family: 'serif',
    theme: 'paper',
    ...JSON.parse(localStorage.prefs || '{}'),
}
let current,
    view,
    selected,
    entries = [],
    info = {},
    busy = false,
    timer
function message(text) {
    clearTimeout(timer)
    const tip = $('toast')
    if ($('popup').open) $('popup').append(tip)
    else document.body.append(tip)
    tip.hidden = false
    tip.textContent = text
    timer = setTimeout(() => (tip.hidden = true), 3600)
}
async function guard(action) {
    try {
        return await action()
    } catch (err) {
        console.error(err)
        message(err.message || String(err))
    }
}
async function api(op, data = {}) {
    const request = { op, ...data }
    const response = window.__TAURI_INTERNALS__
        ? await window.__TAURI_INTERNALS__.invoke('reader', { request })
        : await (
              await fetch('/api', {
                  method: 'POST',
                  headers: {
                      'Content-Type': 'application/json',
                      'X-Reader': sessionStorage.keyReader || '',
                  },
                  body: JSON.stringify(request),
              })
          ).json()
    if (response.error) throw Error(response.error)
    return response.value
}
const listen = (id, fn) => ($(id).onclick = () => guard(fn))
const split = $('readerSplit')
const studyPanel = document.querySelector('aside')
const readingArea = document.querySelector('main')
const savedShare = Number(localStorage.studyPanelShare)
if (savedShare > 0 && savedShare < 1) studyPanel.style.width = savedShare * 100 + '%'
function measureSplit() {
    const width = readingArea.clientWidth
    if (!width || studyPanel.hidden) return
    const share = studyPanel.getBoundingClientRect().width / width
    split.setAttribute('aria-valuenow', Math.round(100 * (1 - share)))
    split.setAttribute('aria-valuetext', '精读侧栏占 ' + Math.round(share * 100) + '%')
    return share
}
function resizePanel(pixels) {
    const width = readingArea.clientWidth
    if (width) studyPanel.style.width = Math.max(0, Math.min(100, pixels / width * 100)) + '%'
}
function saveSplit() {
    const share = measureSplit()
    if (!share) return
    studyPanel.style.width = share * 100 + '%'
    localStorage.studyPanelShare = String(share)
}
function resetSplit() {
    studyPanel.style.width = ''
    localStorage.removeItem('studyPanelShare')
    measureSplit()
}
let drag
split.onpointerdown = e => {
    if (e.button !== 0 || !e.isPrimary) return
    split.setPointerCapture(e.pointerId)
    drag = { id: e.pointerId, x: e.clientX, width: studyPanel.getBoundingClientRect().width }
}
split.onpointermove = e => {
    if (drag?.id !== e.pointerId || (!drag.moved && Math.abs(e.clientX - drag.x) < 2)) return
    drag.moved = true
    resizePanel(drag.width + drag.x - e.clientX)
}
split.onlostpointercapture = e => {
    if (drag?.id !== e.pointerId) return
    if (drag.moved) saveSplit()
    drag = null
}
split.onfocus = measureSplit
split.ondblclick = resetSplit
split.onkeydown = e => {
    if (!['ArrowLeft', 'ArrowRight', 'Enter'].includes(e.key)) return
    e.preventDefault()
    e.stopPropagation()
    if (e.key === 'Enter') return resetSplit()
    resizePanel(studyPanel.getBoundingClientRect().width + (e.key === 'ArrowLeft' ? 24 : -24))
    saveSplit()
}
function panel(show) {
    split.hidden = studyPanel.hidden = !show
    $('toggle').classList.toggle('active', show)
}
function dialog(id, title) {
    for (const key of ['pasteForm', 'chapters', 'settings', 'notebook']) $(key).hidden = id !== key
    $('heading').textContent = title
    if (id==='notebook' && shell) $('popup').show()
    else $('popup').showModal()
    $('popup').scrollTop = 0
}
listen('close', () => $('popup').close())
$('popup').addEventListener('click', (e) => {
    if (e.target === $('popup')) {
        const b = e.target.getBoundingClientRect()
        if (e.clientX < b.left || e.clientX > b.right || e.clientY < b.top || e.clientY > b.bottom)
            e.target.close()
    }
})
listen('hide', () => panel(false))
listen('toggle', () => panel(document.querySelector('aside').hidden))
listen('prev', () => view?.prev())
listen('next', () => view?.next())
$('progress').onchange = (e) => guard(() => view.goToFraction(e.target.value / 1000))
function keys(e) {
    if (
        !view || !$('library').hidden || (shell && document.body.dataset.view!=='reader') ||
        e.altKey ||
        e.ctrlKey ||
        e.metaKey ||
        $('popup').open ||
        e.target.closest?.('input,textarea,select,button')
    )
        return
    if (e.key === 'Escape' && view.cancelCrop?.()) return
    if (e.key === 'Escape' && document.body.classList.contains('immersive')) {
        $('focusReading').click()
        return
    }
    if (e.key === 'Escape') panel(false)
    if (['ArrowLeft', 'ArrowRight', 'PageUp', 'PageDown'].includes(e.key)) {
        e.preventDefault()
        guard(() => (['ArrowLeft', 'PageUp'].includes(e.key) ? view.prev() : view.next()))
    }
}
document.addEventListener('keydown', keys)
$('wordColors').checked = colorsOn()
$('wordColors').onchange = () => {
    setColors($('wordColors').checked)
    previewPage(view,current,api,false)
}
$('pdfFilterMath').onchange = () => {
    const enabled = $('pdfFilterMath').checked
    current.book.filterMath = shelf[current.id].filterMath = enabled
    localStorage.shelf = JSON.stringify(shelf)
    view.refreshWords()
    previewPage(view,current,api,false)
}
$('pdfAutoCollect').onchange = () => {
    current.book.autoCollect = shelf[current.id].autoCollect = $('pdfAutoCollect').checked
    localStorage.shelf = JSON.stringify(shelf)
}
$('autoSense').checked = autoSense()
$('autoSense').onchange = () => {localStorage.autoSense = $('autoSense').checked ? 'on':'off'}
function applyPrefs() {
    document.documentElement.dataset.theme = prefs.theme
    for (const key of ['size', 'line', 'family']) $(key).value = prefs[key]
    $('sizeLabel').value = prefs.size + ' px'
    $('lineLabel').value = prefs.line
    for (const b of document.querySelectorAll('button[data-theme]'))
        b.classList.toggle('active', b.dataset.theme === prefs.theme)
    localStorage.prefs = JSON.stringify(prefs)
    if (view && !current.book.pdf) style(view, prefs)
}
for (const key of ['size', 'line', 'family'])
    $(key).oninput = (e) => {
        prefs[key] = key === 'family' ? e.target.value : Number(e.target.value)
        applyPrefs()
    }
for (const b of document.querySelectorAll('button[data-theme]'))
    b.onclick = () => {
        prefs.theme = b.dataset.theme
        applyPrefs()
    }
listen('font', () => dialog('settings', '阅读设置'))
listen('import', () => $('file').click())
listen('paste', () => {
    dialog('pasteForm', '粘贴英文')
    $('pasteBody').focus()
})
listen('readPaste', async () => {
    await openBook(new File([$('pasteBody').value], ($('pasteTitle').value.trim() || '英文摘录') + '.txt'))
    $('pasteBody').value = ''
    $('pasteTitle').value = ''
    $('pasteForm').hidden = true
})
$('file').onchange = (e) => {
    const file = e.target.files[0]
    e.target.value = ''
    if (file) guard(() => openBook(file))
}
const library = createShelf({ shelf, button, guard, open: reopen, sample: () => openBook(sample()) })
function readingPage(key) {
    if (shell) return shell.go(key)
    // Standalone web reader has no desktop navigation rail.
    const onShelf = key === 'shelf'
    $('workspace').hidden = $('library').hidden = !onShelf
    document.querySelector('main').inert = document.querySelector('header').inert = onShelf
    if (onShelf) library.show()
}
listen('shelf', () => readingPage('shelf'))
listen('toc', () => {
    const el = $('chapters')
    el.replaceChildren()
    function walk(items, depth = 0) {
        for (const x of items) {
            const row = button(
                x.label || '未命名章节',
                async () => {
                    if (x.href != null) {
                        $('popup').close()
                        await view.goTo(x.href)
                    }
                },
                'item',
            )
            row.style.paddingLeft = 8 + depth * 16 + 'px'
            if (x.label === $('chapter').textContent) row.classList.add('active')
            el.append(row)
            if (x.subitems) walk(x.subitems, depth + 1)
        }
    }
    walk(
        current.book.toc?.length
            ? current.book.toc
            : current.book.sections.map((_, i) => ({ label: '第 ' + (i + 1) + (current.book.pdf ? ' 页' : ' 节'), href: i })),
    )
    dialog('chapters', current.book.pdf && !current.book.toc.length ? '按页跳转' : '目录')
    if (current.book.pdf) el.querySelector('.active')?.scrollIntoView({block:'center'})
})
function relocate(loc) {
    const meta = shelf[current.id]
    const percent = Math.round((loc.fraction || 0) * 100) + '%'
    $('section').textContent =
        String((loc.section?.current ?? 0) + 1).padStart(2, '0') +
        '  /  ' +
        String(current.book.sections.length).padStart(2, '0')
    $('chapter').textContent = loc.tocItem?.label || meta.title
    $('progress').value = Math.round((loc.fraction || 0) * 1000)
    $('percent').value = percent
    if (loc.zoom) meta.zoom = loc.zoom
    Object.assign(meta, { cfi: loc.cfi, percent, chapter: $('chapter').textContent, time: Date.now() })
    localStorage.shelf = JSON.stringify(shelf)
    previewPage(view, current, api)
}
const marks = () => entries.flatMap(e => ['known','ignored'].includes(e.level) ? [] :
    e.places.filter(p => p.doc === current?.id).map(p => p.cfi))
async function reopen(id, anchor) {
    if (busy) throw Error('正在打开书籍')
    if (current?.id === id) {
        await readingPage('reader')
        if (anchor) await view.goTo(anchor)
        return
    }
    const file = await fileStore(id)
    if (!file) throw Error('本机未找到书籍，请重新导入同一文件')
    await openBook(file, anchor, true)
}
async function openBook(file, anchor, stored = false) {
    if (busy) throw Error('正在打开书籍')
    busy = true
    try {
        const parsed = await parse(file)
        const pdf = !!parsed.book.pdf
        const previous = shelf[parsed.id]
        let v, ready = false
        const onSelect = x => guard(() => study(x, !x.manualOnly))
        const onPage = (loc, zoomOnly = false) => {
            if (v !== view || !ready) return
            if (zoomOnly) {
                shelf[parsed.id].zoom = loc.zoom
                localStorage.shelf = JSON.stringify(shelf)
            } else if ($('workspace').hidden && (!shell || document.body.dataset.view === 'reader')) relocate(loc)
        }
        try {
            if (!pdf) {
                v = document.createElement('foliate-view')
                await v.open(parsed.book)
            }
            if (!stored) await fileStore(parsed.id, file)
            if (pdf) {
                parsed.book.filterMath = previous?.filterMath !== false
                parsed.book.autoCollect = previous?.autoCollect !== false
                const { createPdfView } = await import('./pdf-view.js')
                v = createPdfView(parsed.book, { onSelect, onPage, marks, fail:message, zoom:previous?.zoom,
                    cover:blob=>{ if (blob) fileStore('cover:'+parsed.id,blob).catch(()=>{}) } })
            }
        } catch (err) {
            parsed.book.destroy?.()
            throw err
        }
        const start = anchor || previous?.cfi
        if (view) {
            view.close()
            current.book.destroy?.()
        }
        view = v
        current = parsed
        selected = null
        chats.clear()
        $('toChat').hidden = true
        if (!$('pasteForm').hidden) $('popup').close()
        $('pdfTools').hidden = $('pdfOptions').hidden = !pdf
        if (pdf) {
            $('pdfFilterMath').checked = parsed.book.filterMath
            $('pdfAutoCollect').checked = parsed.book.autoCollect
        }
        $('settings').classList.toggle('pdf-settings',pdf)
        $('withPrev').parentElement.lastChild.textContent = pdf ? ' 附上同页前文' : ' 附上同章前文'
        $('hint').textContent = pdf ? '点英文单词查义，拖选文字精读。公式、图表或扫描页可用「框选讲解」。上方页码按 PDF 文件计数。' : '单击英文单词查义并自动收藏，或拖选一段原文进行讲解。可在阅读设置中关闭点词自动选义。'
        $('page').replaceChildren(pdf ? v.root : v)
        $('title').textContent = parsed.title
        $('selection').hidden = true
        $('hint').hidden = false
        shelf[parsed.id] = {
            ...previous,
            title: parsed.title,
            type: file.name.split('.').at(-1).toUpperCase(),
        }
        try {
            if (pdf) await v.init(start)
            else {
                wire(v, onSelect, keys, onPage, marks, message)
                v.renderer.setAttribute('max-column-count', '1')
                v.renderer.setAttribute('margin', '16px')
                v.renderer.setAttribute('gap', '4.5%')
                v.renderer.setAttribute('max-inline-size', '1000px')
                style(v, prefs)
                await v.init({ lastLocation: start })
                if (!v.renderer.getContents()[0]?.doc) throw Error('书籍无法显示，请从书架另选文件')
            }
        } catch (err) {
            v.close()
            parsed.book.destroy?.()
            current = view = null
            if (previous) shelf[parsed.id] = previous
            else delete shelf[parsed.id]
            await readingPage('shelf')
            throw err
        }
        ready = true
        localStorage.last = parsed.id
        if (v.lastLocation) relocate(v.lastLocation)
        await readingPage('reader')
        if (file.name === 'The Last Ferry.txt' && !previous && !anchor) {
            const { doc, index } = v.renderer.getContents()[0]
            const n = doc.querySelectorAll('p')[1]?.firstChild
            const at = n?.data?.indexOf('unanimous') ?? -1
            if (at >= 0) {
                const r = doc.createRange()
                r.setStart(n, at)
                r.setEnd(n, at + 9)
                await study(extract(v, doc, index, r))
            }
        }
    } finally {
        busy = false
    }
}
function saved(x) {
    return entries.find((e) => e.places.some((p) => p.doc === x.id && p.cfi === x.cfi))
}
function saveLabel(x) {
    const known = x.readState==='known'
    const ignored = x.readState==='ignored'
    const active = !known && !ignored && entries.some(e=>e.term===x.term)
    x.inNotebook = active
    $('save').classList.toggle('saved', active)
    $('save').lastChild.textContent = active ? '移出生词本 · 标为已掌握' : ignored ? '已忽略 · 重新加入生词本' : known ? '已掌握 · 重新加入生词本' : '加入生词本'
    $('save').title = active ? '保留所有例句、原声、笔记和听力进度' : '加入生词本'
}
async function updateMarks(before) {
    if (!view || !current) return
    if (current.book.pdf) return view.annotate()
    const after = new Set(marks())
    const changes=[]
    for(const cfi of before) if(!after.has(cfi)) changes.push(view.deleteAnnotation({value:cfi}))
    for(const cfi of after) if(!before.has(cfi)) changes.push(view.addAnnotation({value:cfi}))
    if ((await Promise.allSettled(changes)).some(r=>r.status==='rejected'))
        message('词库已保存，部分原文标记未能刷新')
}
async function reloadEntries() {
    const before = new Set(marks())
    entries = await api('list')
    await updateMarks(before)
    return entries
}
async function reflectReading(terms,state) {
    const changed = new Set(terms)
    const before = new Set(marks())
    for(const entry of entries) if(changed.has(entry.term)) entry.level = state
    if (selected && changed.has(selected.term)) showReadingState(selected,state)
    await updateMarks(before)
}
// Keep only the current book's recent conversations in memory.
const chats = new Map()
function selectChat(x) {
    const chat = chats.get(x.sentenceKey) ?? { history: [], draft: '', withPrev: false }
    chats.delete(x.sentenceKey)
    chats.set(x.sentenceKey, chat)
    if (chats.size > 40) chats.delete(chats.keys().next().value)
    x.chat = chat
    $('withPrev').checked = chat.withPrev
    $('withPrev').disabled = !x.prior
    $('context').textContent = (chat.withPrev ? x.prior + '\n\n' : '') + x.sentence
    $('question').value = chat.draft
    $('answers').replaceChildren()
    chat.history.forEach(renderTurn)
}
function renderTurn(turn) {
    const { question, label, quote, answer } = turn
    const heading = elem('b', (label || question) + (quote.length <= 45 ? ' · ' + quote : ''))
    heading.title = question
    $('answers').append(heading, elem('p', answer))
    if (quote.length <= 80 && /^[a-zA-Z’' -]+$/.test(quote) && quote.split(/\s+/).length <= 6) {
        const save = button(turn.saved ? '已存入笔记' : '存入「' + quote + '」笔记',async()=>{
            save.disabled = true
            try {
                const { term } = await api('lookup',{word:quote})
                await api('append_note',{term,body:quote+' · '+(label || question)+'\n'+answer})
                turn.saved = true
                save.textContent = '已存入笔记'
                message('已保存到 '+term+' 的词条档案')
            } finally { save.disabled = !!turn.saved }
        },'save-turn')
        save.disabled = !!turn.saved
        $('answers').append(save)
    }
}
$('question').oninput = () => { selected.chat.draft = $('question').value }
function resetChat() {
    const { chat } = selected
    chat.withPrev = $('withPrev').checked
    chat.history = []
    chat.model = ''
    chat.ticket = null
    selectChat(selected)
    setAsking()
}
$('withPrev').onchange = resetChat
listen('newChat', resetChat)
listen('toChat', () => {
    const target = $('answers').lastElementChild || $('presets')
    target.scrollIntoView({ block: 'center' })
})

// Order saves, removals and notebook snapshots even when the reader clicks quickly.
let pendingWrite = Promise.resolve()
function ordered(work) {
    pendingWrite = pendingWrite.then(work, work)
    return pendingWrite
}
function entryData(x) {
    return { doc: x.id, cfi: x.cfi, word: x.quote, title: x.title, chapter: x.chapter, sentence: x.sentence }
}
async function lookupAndSave(x, v) {
    const already = saved(x)
    let result
    try {
        result = await api('lookup_save', entryData(x))
    } catch {
        message('未能自动收藏 ' + x.quote + '，可稍后手动加入')
        return api('lookup', { word: x.quote })
    }
    if (result.id && v===view) {
        const before = new Set(marks())
        let entry = entries.find(e=>e.id===result.id)
        if (!entry) {
            entry = { id: result.id, term: result.term, places: [] }
            entries.push(entry)
        }
        if (already?.id!==result.id) entry.places.push({doc:x.id,cfi:x.cfi})
        for (const e of entries) if (e.term===result.term) e.level=result.readState
        await updateMarks(before)
    }
    return result
}
let stateRevision = 0
async function changeReadingState(x, next, add=false) {
    if (selected!==x) return
    ++stateRevision
    const bar = $('wordState')
    $('save').disabled = true
    for (const child of bar.children) child.disabled = true
    try {
        await ordered(async()=>{
            if (add) {
                const result = await api('save',entryData(x))
                await reloadEntries()
                if (selected===x) showReadingState(x,result.readState)
            } else {
                await api('states',{terms:[x.term],skill:'read',state:next})
                await reflectReading([x.term],next)
            }
        })
        previewPage(view,current,api,false)
    } finally {
        if (selected===x) {
            $('save').disabled = false
            for (const child of bar.children) child.disabled = false
        }
    }
}
function showReadingState(x, state) {
    if (x !== selected) return
    x.readState = state
    saveLabel(x)
    if (!/^[a-z]+(?:[-’'][a-z]+)*$/i.test(x.quote)) return
    const currentState = state==='consolidating' ? 'learning' : state
    const bar = $('wordState')
    bar.hidden = false
    bar.replaceChildren()
    for (const [next, title, hint] of [
        ['known','已掌握','标为阅读已掌握，并移出生词本'],
        ['learning','在学','加入阅读复习'],
        ['new','生词','标为生词，暂停阅读复习'],
        ['ignored','忽略','忽略这个词，移出生词本和待筛选，保留原句和记录'],
    ]) {
        const b = button(title, async () => {
            const add = next==='new' && !entries.some(e=>e.term===x.term)
            if ((next===currentState && !add) || selected!==x) return
            await changeReadingState(x,next,add)
        })
        b.dataset.group = next==='ignored' ? 'ignored' : readingGroup(next)
        b.setAttribute('aria-pressed', String(next===currentState))
        b.title = hint
        bar.append(b)
    }
}
async function syncReadingState(x) {
    if (!x?.term) return
    const ticket = ++stateRevision
    const state = await api('read_state',{term:x.term})
    if (ticket===stateRevision && selected===x) await reflectReading([x.term],state)
}
$('popup').addEventListener('close',()=> {
    if (!$('notebook').hidden) guard(()=>syncReadingState(selected))
})

async function study(x, collect = false) {
    if (x.doc && selected?.doc === x.doc) selected.doc.defaultView.CSS.highlights?.delete('focus')
    selected = x
    $('wordState').hidden = true
    x.id = current.id
    x.title = current.title
    x.chapter = $('chapter').textContent.slice(0, 120)
    if (x.image) CSS.highlights?.delete('focus')
    else focus(x.doc, x.r, collect)
    panel(true)
    $('hint').hidden = true
    $('selection').hidden = false
    const word =
        x.quote.length <= 120 && /^[a-zA-Z’' -]+$/.test(x.quote) && x.quote.split(/\s+/).length <= 10
    $('word').textContent = x.image ? '框选讲解' : word ? x.quote : '选段精读'
    $('sourceLabel').textContent = x.image ? x.sentence : '原文'
    $('quote').hidden = $('preview').hidden = !!x.image
    $('cropPreview').hidden = $('cropNotice').hidden = !x.image
    if (x.image) $('cropPreview').src = x.image
    else $('cropPreview').removeAttribute('src')
    $('question').placeholder = x.image ? '这一步是怎么推出来的？' : '解释这里的意思和用法'
    $('word').style.fontSize = word && x.quote.length < 15 ? '' : '24px'
    stopDictionary()
    for (const k of ['meaning', 'other']) $(k).replaceChildren()
    $('quote').textContent = x.sentence
    selectChat(x)
    showPresets(word && x.quote.split(/\s+/).length <= 3)
    showService()
    $('save').hidden = !word
    $('save').disabled = true
    $('speak').hidden = !!x.image || !window.speechSynthesis
    document.querySelector('aside').scrollTop = 0
    if (!word) return
    saveLabel(x)
    const v = view
    const result = collect && current.book.autoCollect !== false
        ? await ordered(() => lookupAndSave(x, v))
        : await api('lookup', { word: x.quote })
    if (result.sources.some(s=>s.code==='oald9')) {
        const mode = collect && autoSense() ? 'auto' : 'cached'
        const previous = result.previousSense
        result.suggestion = previous && (previous.priority>=2 || mode==='cached')
            ? Promise.resolve(previous)
            : api('sense',{word:x.quote, sentence:x.sentence, mode})
        // Even if selection changed during a lookup, let that result populate the shared cache.
        result.suggestion.catch(()=>{})
    }
    if (selected !== x) return
    x.term = result.term
    if (result.readState) showReadingState(x,result.readState)
    else await syncReadingState(x)
    if (selected!==x) return
    $('speak').hidden = !!Object.keys(result.voices).length || !window.speechSynthesis
    if (info.dictionary) renderDictionary($('meaning'), { ...result, surface: x.quote, sentence: x.sentence }, api, button)
    else $('meaning').textContent = '离线词典未安装'
    $('save').disabled = false
    const related = entries.filter((e) => e.term === x.term && e !== saved(x))
    $('other').append(button('词条档案', () => notebook(x.term)))
    if (related.length)
        $('other').append(button('查看其他 ' + related.length + ' 条例句', () => notebook(x.term)))
}
listen('speak', () => {
    speechSynthesis.cancel()
    const speech = new SpeechSynthesisUtterance(selected.quote)
    speech.lang = 'en-US'
    speech.rate = 0.9
    const voice = speechSynthesis.getVoices().find((v) => v.localService && v.lang.startsWith('en'))
    if (!voice) throw Error('系统中没有可用的本地英语语音')
    speech.voice = voice
    speechSynthesis.speak(speech)
})
listen('save', async () => {
    const x = selected
    if (!x?.term) return
    const remove = x.inNotebook
    await changeReadingState(x,remove?'known':'new',!remove)
    if (selected===x) message(remove?'已掌握，已移出生词本。原句和记录已保留。':'已加入生词本')
})
const wordPrompts = [
    ['语境释义', '选中的词或短语在这里具体是什么意思？结合原文线索说明为什么这样理解。'],
    ['常用搭配', '指出选词在原文中的搭配，再给两个同义用法的常见搭配和简短的中英例句。'],
    ['近义辨析', '用两个近义表达和选词做比较，解释换到这句话里语气或含义会有什么变化。'],
]
const passagePrompts = [
    ['逐句精读', '逐句对照所选英文和自然中文，解释每句最容易误解的地方，最后说明句间联系。'],
    ['重点表达', '选出这段中最值得学的一到三个短语或习惯表达，说明本处含义并各给一个简短例句。'],
    ['弦外之音', '结合措辞分析这段话的语气和可能的言外之意。指出依据，区分原文明说的内容和推测。'],
]
function showService() {
    $('cropNotice').textContent = info.vision || info.ai
        ? '点快捷问题或发送后，图片问答模型会收到上图、问题和最近两轮对话。'
        : '请先在「设置 → 分任务模型」配置图片问答。'
    $('aiNote').textContent = selected?.image ? '只发送框内原图。追问时会再次附上这张图。'
        : info.ai ? '提问时发送预览材料与本次对话。点词选义可在阅读设置中关闭。' : '请在「设置 → 分任务模型」保存 API 配置'
}
function showPresets(short) {
    const prompts = selected.image ? [
        ['逐步推导','先说明已知条件与目标，再逐步推导图中的公式，明确每一步用到的定义和性质。'],
        ['解释符号','逐个解释图中的符号、上下标、维度和数学含义，指出容易混淆的地方。'],
        ['直观理解','用直观语言解释图中内容，再用一个简单的具体例子帮助理解。'],
        ['对照翻译','按图中顺序逐句中英对照翻译，保留公式与符号。'],
        ['读懂图表','结合标注说明图表表达了什么，以及它与旁边文字或公式的关系。'],
        ['补充基础','理解这部分需要哪些基础知识？从定义开始，按依赖顺序讲清楚。'],
    ] : [
        short
            ? ['翻译本句', '只把选词所在的句子译成自然的中文，保留原文语气，不翻译额外上文。']
            : ['翻译选段', '只将所选片段译成自然的中文，保留语气和分段，不翻译额外上文。'],
        ['拆解语法', '拆解所选内容及其所在句的语法。先找主干，再按原文顺序解释从句、修饰关系和难点。'],
        ['指代省略', '逐一指出代词的指代和省略的成分，必要时补全英文。若依据不足，说明还需哪些上文，不要猜剧情。'],
        ...(short ? wordPrompts : passagePrompts),
    ]
    $('presets').replaceChildren(...prompts.map(([label, prompt]) => {
        const action = button(label, () => ask(prompt, action))
        action.type = 'button'
        action.title = prompt
        return action
    }))
    setAsking()
}
function setAsking(action = null) {
    const pending = Boolean(selected?.chat.ticket)
    const turns = selected.chat.history.length
    $('newChat').hidden = $('toChat').hidden = !pending && !turns
    $('toChat').textContent = pending ? '讲解中…' : '本句对话 ' + turns
    const configured = info.ai || (selected.image && info.vision)
    const disabled = pending || !configured
    chatModel($('chatModel'), info.chatModels?.[selected.image ? 'image' : 'text'], selected.chat, pending)
    for (const b of $('presets').children) {
        b.disabled = disabled
        b.classList.toggle('pending', b === action)
    }
    $('send').disabled = disabled
    $('send').lastChild.textContent = pending ? '讲解中…' : '发送'
    $('askStatus').textContent = pending ? '正在讲解…' : configured ? '点击直接发送' : '未配置服务'
}
$('ask').onsubmit = (e) => {
    e.preventDefault()
    guard(() => ask($('question').value.trim() || (selected?.image ? '请详细讲解图中内容' : '解释这里的意思和用法')))
}
async function ask(question, action = null) {
    if (!selected || $('send').disabled) return
    const original = selected
    const { chat, quote } = original
    const ticket = (chat.ticket = Symbol())
    const draft = chat.draft
    setAsking(action)
    try {
        const answer = await api('ask', {
            quote,
            chatModel: chat.model || '',
            context: $('context').textContent,
            ...(original.image ? {image:original.image} : {}),
            question,
            history: chat.history.slice(-2).map(({ question, quote, answer }) =>
                ({ question, quote, answer: answer.slice(0, 3000) })),
        })
        if (chat.ticket !== ticket) return
        const turn = { question, label: action?.textContent, quote, answer }
        chat.history.push(turn)
        if (!action && chat.draft === draft) chat.draft = ''
        if (selected?.chat !== chat) return
        $('question').value = chat.draft
        renderTurn(turn)
        if (selected === original) $('answers').lastChild.scrollIntoView({ block: 'nearest' })
    } catch (err) {
        if (selected?.chat === chat && chat.ticket === ticket) message(err.message || String(err))
    } finally {
        if (chat.ticket === ticket) {
            chat.ticket = null
            if (selected?.chat === chat) setAsking()
        }
    }
}
async function jump(p, e) {
    if (!shell) $('popup').close()
    await reopen(p.doc, p.cfi)
    if (current.book.pdf) {
        const location = view.extract(p.cfi)
        if (location.quote.replaceAll('’',"'") !== e.surface) throw Error('这处原文位置已变化，请核对保存的例句')
        return study(location)
    }
    const { index, anchor } = view.resolveCFI(p.cfi)
    const doc = view.renderer.getContents().find((t) => t.index === index)?.doc
    const r = doc && anchor(doc)
    if (
        !r ||
        r
            .toString()
            .trim()
            .replaceAll('’', "'")
            .replace(/\s+/g, ' ')
            .replace(/^['-]+|['-]+$/g, '') !== e.surface
    )
        throw Error('这处原文位置已变化，请核对保存的例句')
    await study(extract(view, doc, index, r))
}
let shell
const notebook = (term='') => shell ? shell.go('words',term) : openCenter(term)
async function refreshReader() {
    await ordered(reloadEntries)
    await syncReadingState(selected)
    previewPage(view,current,api,false)
}
async function refreshInfo() {
    info=await api('info')
    if(selected?.chat) {
        setAsking()
        showService()
    }
}
const openCenter = createCenter({
    onTab:tab=>shell?.syncTab(tab),
    gameOrigin:window.__TAURI_INTERNALS__ ? id=>shell.go('game',id) : null,
    api, button, guard, message, dialog, jump,
    loadEntries: () => ordered(reloadEntries), reflectReading,
    getBook: () => current, getView: () => view,
})
listen('vocab', () => notebook())
guard(async () => {
    applyPrefs()
    panel(true)
    window.speechSynthesis?.getVoices()
    ;[info, entries] = await Promise.all([api('info'), api('list')])
    const route = window.__TAURI_INTERNALS__ && await window.__TAURI_INTERNALS__.invoke('start_page')
    document.body.classList.remove('starting')
    if(route) {
        shell=createShell({api,button,guard,message,notebook:openCenter,library,book:()=>shelf[localStorage.last],
            savedGame:()=>entries.find(e=>e.audio && e.sentence && !e.places.length),panel,refreshReader,refreshInfo})
        await shell.navigate(route)
        window.addEventListener('tingye-open',e=>guard(()=>shell.navigate(e.detail)))
        await window.__TAURI_INTERNALS__.invoke('navigation_ready')
    } else readingPage('shelf')
})
