// The Python bridge supplies plain text only. Never inject dictionary markup.
const node = (tag, content, cls = '') => {
    const el = document.createElement(tag)
    el.className = cls
    el.textContent = content
    return el
}
const labels = { oald9: '牛津双解', student: '牛津英英', ecdict: 'ECDICT' }
const accents = { gb: '英音', us: '美音' }
const parts = {
    noun: 'n.', verb: 'v.', adjective: 'adj.', adverb: 'adv.', pronoun: 'pron.',
    preposition: 'prep.', conjunction: 'conj.', determiner: 'det.', 'phrasal verb': '短语动词',
    idiom: '习语', 'modal verb': '情态动词', 'auxiliary verb': '助动词', exclamation: '感叹词',
}
let recording, serial = 0
export function stopDictionary() {
    serial++
    recording?.pause()
}
function exampleList(examples) {
    const details = node('details', '', 'examples')
    details.append(node('summary', '例句 · ' + examples.length))
    for (const [en, zh] of examples) {
        details.append(node('div', en, 'english'))
        if (zh) details.append(node('div', zh, 'chinese'))
    }
    return details
}
function renderSense(sense, index) {
    const el = node('div', '', 'dict-sense')
    const pos = parts[sense.pos] || sense.pos
    el.append(node('span', (index + 1) + (pos ? '  ' + pos : ''), 'sense-num'))
    if (sense.zh) el.append(node('strong', sense.zh))
    if (sense.en) el.append(node(sense.zh ? 'div' : 'span', sense.en, 'english'))
    if (sense.usage) el.append(node('div', sense.usage, 'usage'))
    if (sense.examples.length) el.append(exampleList(sense.examples))
    return el
}
export const autoSense = () => localStorage.autoSense !== 'off'

// Only an intentional lookup may issue a cloud request. Reopening history is cache-only.
export function senseControl(api, button, word, sentence, save, saveLabel, {game=false, initial, mark, previous, automatic=autoSense()}={}) {
    const area = node('div', '', 'local-sense')
    const input = {word,sentence,game}
    const ask = button('语境选义', () => load(api('sense', {...input, mode:automatic?'interactive':'local'})), 'quiet-action')
    ask.title = automatic ? '优先使用已保存的问答 API，失败时尝试本地模型' : '使用缓存或本地模型'
    area.append(ask)
    function show(result) {
        const {head, pick, options, label, key} = result
        const menu = node('select', '')
        menu.setAttribute('aria-label','核对原句义项')
        menu.add(new Option('词典未收录或不确定',0))
        options.forEach((label,i)=>menu.add(new Option(label,i+1)))
        menu.value = String(pick)
        const summary = node('div','','local-summary')
        const use = button(saveLabel, async () => {
            const i = Number(menu.value)
            use.disabled = menu.disabled = true
            try {
                const updated = await api('sense_confirm',{...input,key,pick:i})
                if (i) await save(head+' · '+options[i-1]+'\n'+sentence)
                show(updated)
            } catch (error) {
                menu.disabled = use.disabled = false
                throw error
            }
        }, 'quiet-action')
        menu.onchange = () => {
            const i = Number(menu.value)
            const same = i === pick
            const confirmed = same && result.model === 'manual'
            const source = same ? (result.fallback?'API 暂不可用 · ':'') + label + (result.cached?' · 缓存':'') : '待确认'
            summary.textContent = source+' · '+head+' · '+(i?options[i-1]:'暂无匹配')
            use.textContent = confirmed ? '已确认' : !i ? '确认未收录' : saveLabel
            use.disabled = confirmed
            mark?.(head,i)
        }
        menu.onchange()
        area.replaceChildren(summary,menu,use)
    }
    async function load(request) {
        ask.textContent = '语境分析中…'
        ask.disabled = true
        try {
            const result = await request
            if (!area.isConnected) return
            if (result) show(result)
            else ask.textContent = '语境选义'
        } catch (e) {
            ask.textContent = '重新选义'
            const error = node('span',String(e.message || e),'subtle')
            area.querySelector('.subtle')?.remove()
            area.append(error)
            area.title = String(e.message || e)
        } finally { ask.disabled = false }
    }
    if (previous?.priority===1) {
        const line = previous.pick ? previous.options[previous.pick-1] : '暂无匹配'
        area.prepend(node('div',previous.label+' · 缓存 · '+line,'local-summary'))
        mark?.(previous.head,previous.pick)
    }
    if (initial) load(initial)
    return area
}

export function renderDictionary(container, result, api, button) {
    const tools = node('div', '', 'dict-tools')
    const ipa = result.phonetic ? '/' + result.phonetic + '/' : ''
    const note = result.surface?.toLowerCase() !== result.ipaHead ? result.ipaHead + '  ' : ''
    tools.append(node('span', note + ipa, 'dict-ipa'))
    for (const [accent, title] of Object.entries(accents)) {
        const name = result.voices[accent]
        if (!name) continue
        const play = button('▷ ' + title, async () => {
            stopDictionary()
            window.speechSynthesis?.cancel()
            const ticket = serial
            const bytes = await api('dictionary_media', {name})
            if (ticket !== serial || !play.isConnected) return
            recording = new Audio('data:audio/mpeg;base64,' + bytes)
            await recording.play()
        }, 'audio-cue')
        play.title = '牛津学生词典 · ' + title
        tools.append(play)
    }
    if (result.frequency) tools.append(node('span', result.frequency, 'subtle'))
    const tabs = node('div', '', 'dict-tabs')
    tabs.setAttribute('role', 'group')
    tabs.setAttribute('aria-label', '选择词典')
    const body = node('div', '', 'dict-body')
    container.replaceChildren(tools, tabs, body)
    let match
    function mark(head, i) {
        match = {head,i}
        for (const el of body.querySelectorAll('.dict-sense'))
            el.classList.toggle('sense-match',el.dataset.head===head && Number(el.dataset.number)===i)
        const target = body.querySelector('.sense-match')
        if (!target) return
        // Wait for the suggestion controls to lay out. Scroll only the definitions,
        // leaving the book, outer sidebar and the user's chosen dictionary alone.
        requestAnimationFrame(() => {
            if (!target.isConnected || !target.classList.contains('sense-match')) return
            const top = target.getBoundingClientRect().top - body.getBoundingClientRect().top - body.clientTop
            if (top < 0 || top + target.offsetHeight > body.clientHeight)
                body.scrollTop += top - 4
        })
    }
    if (result.sentence && result.sources.some(src => src.code === 'oald9')) {
        const save = text => api('append_note', {term: result.term, body: text})
        tools.after(senseControl(api, button, result.surface, result.sentence, save, '确认并记入笔记', {initial:result.suggestion,mark,previous:result.previousSense,game:result.game,automatic:result.automatic}))
    }
    if (!result.sources.length) {
        body.textContent = '离线词典暂无释义，可直接收藏或提问'
        return
    }
    function show(source) {
        for (const tab of tabs.children)
            tab.setAttribute('aria-pressed', String(tab.dataset.source === source.code))
        body.replaceChildren()
        if (source.text) body.append(node('div', source.text, 'dict-fallback'))
        for (const doc of source.articles || []) {
            if (source.articles.length > 1 || doc.head !== result.surface?.toLowerCase())
                body.append(node('b', doc.head, 'dict-head'))
            if (doc.pictures.length) {
                const gallery = node('div', '', 'dict-pictures')
                doc.pictures.forEach((name, i) => gallery.append(button('图解 ' + (i + 1), async () => {
                    const bytes = await api('dictionary_media', {name})
                    if (!gallery.isConnected) return
                    const dialog = document.getElementById('illustration')
                    const image = new Image()
                    image.alt = doc.head + ' · 词典图解'
                    image.src = 'data:image/jpeg;base64,' + bytes
                    dialog.replaceChildren(button('关闭图解', () => dialog.close()), image)
                    dialog.showModal()
                    dialog.onclose = () => dialog.replaceChildren()
                })))
                body.append(gallery)
            }
            doc.senses.forEach((sense,i)=>{
                const el = renderSense(sense,i)
                if (source.code==='oald9') {
                    el.dataset.head = doc.head
                    el.dataset.number = String(i+1)
                }
                body.append(el)
            })
        }
        body.scrollTop = 0
        if (match) mark(match.head,match.i)
    }
    for (const src of result.sources) {
        const tab = button(labels[src.code] || src.label, () => show(src))
        tab.dataset.source = src.code
        tab.title = src.label
        tabs.append(tab)
    }
    show(result.sources[0])
}
