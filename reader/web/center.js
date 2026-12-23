import { renderDictionary, stopDictionary, senseControl } from './dictionary.js'
import { analyze, previewPage, scanSenses, readingGroup, colorsOn, setColors } from './material.js'

const labels = { unknown: '未判定', new: '生词', learning: '学习中', consolidating: '巩固中', known: '已掌握', ignored: '忽略' }
const skills = { read: '阅读', listen: '听力' }
const ratings = ['', '忘了', '困难', '记得', '简单']
const fmt = n => n.toLocaleString('zh-CN')
const date = t => t ? new Date(t * 1000).toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '待开始'
const $ = id => document.getElementById(id)
function el(tag, text = '', cls = '') {
    const node = document.createElement(tag)
    node.className = cls
    node.textContent = text
    return node
}
function box(cls, ...kids) {
    const b = el('div', '', cls)
    b.append(...kids)
    return b
}
function select(options, current, change) {
    const s = el('select')
    for (const [k, name] of Object.entries(options)) s.add(new Option(name, k))
    s.value = current
    s.onchange = () => change(s.value)
    return s
}
const chip = level => el('span', labels[level], 'chip ' + level)
const muted = text => el('span', text, 'subtle')
const title = text => el('h3', text)

export function createCenter({ onTab, gameOrigin, api, button, guard, message, dialog, loadEntries, reflectReading, jump, getBook, getView }) {
    const root = $('notebook')
    const content = box('hub-content')
    let data, words, groups, page, focusTerm, session = 0, audio, playback = 0
    let query = '', filter = '', source = '', sort = 'processed', material, selectedTab
    let custom = ''
    const drafts = new Map()
    function stop() {
        playback++
        audio?.pause()
        speechSynthesis?.cancel()
        stopDictionary()
    }
    function examples(term) { return groups.get(term) || [] }
    async function sound(example, word, voices = {}) {
        stop()
        const ticket = playback
        const file = voices.gb || voices.us
        if (!example?.audio && !file) {
            const voice = speechSynthesis.getVoices().find(v => v.localService && v.lang.startsWith('en'))
            if (!voice) throw Error('没有可用的本机英语声音，可选择有原声的例句')
            const speech = new SpeechSynthesisUtterance(word)
            speech.voice = voice
            speech.lang = voice.lang
            speechSynthesis.speak(speech)
            return
        }
        const url = example?.audio
            ? 'data:audio/ogg;base64,' + await api('audio', { id: example.id })
            : 'data:audio/mpeg;base64,' + await api('dictionary_media', { name: file })
        if (ticket !== playback) return
        audio = new Audio(url)
        try { await audio.play() } catch (e) { if (ticket === playback) throw e }
    }
    async function refresh(reload = false, prepare = false) {
        const [result, entries] = await Promise.all([api('study', { prepare }), reload ? loadEntries() : null])
        data = result
        words = new Map(data.words.map(w => [w.term, w]))
        if (entries) groups = Map.groupBy(entries, e => e.term)
    }
    const wordOf = term => words.get(term) || { term, read: 'unknown', listen: 'unknown', plans: {}, hits: 0, seen: 0, reviews: 0, note: '' }
    async function setState(terms, skill, state) {
        const collect = skill==='read' && state==='new' && terms.some(t=>!examples(t).length)
        await api('states', { terms, skill, state, collect })
        if (skill==='read') await reflectReading(terms,state)
        await refresh(collect)
        updateBadge()
    }
    // A tab switch can arrive before the last Oxford/checklist write has refreshed the list.
    let analysisWrites = Promise.resolve(), analysisChanged = false
    function processAnalysis(action) {
        const task = analysisWrites.then(action)
        // The button's guard reports failures. Keep later writes and navigation usable.
        analysisWrites = task.then(() => { analysisChanged = true }, () => {})
        return task
    }
    function markAnalysis(terms, state) {
        return processAnalysis(() => setState(terms, 'read', state))
    }
    const tabs = { words: '我的词汇', review: '今日复习', material: '阅读分析', stats: '学习记录' }
    const nav = box('hub-nav')
    const badge = el('span', '', 'queue-size')
    function updateBadge() {
        const pending = data.refill.pending
        badge.textContent = data.queue.length + pending
        badge.title = pending ? '含进入复习时将自动加入的 '+pending+' 个生词' : '今日可复习卡片'
    }
    for (const [id, text] of Object.entries(tabs)) {
        const item = button(text, () => show(id, true))
        item.dataset.tab = id
        if (id === 'review') item.append(badge)
        nav.append(item)
    }
    root.append(nav, content)
    $('popup').addEventListener('close', () => {
        if (!root.hidden) {
            stop()
            session++
            previewPage(getView(), getBook(), api, false)
        }
    })
    async function show(id, viaTab = false) {
        const turn=++session
        stop()
        page = id
        onTab?.(id)
        for (const b of nav.children) b.setAttribute('aria-pressed', String(b.dataset.tab === id))
        content.replaceChildren()
        content.scrollTop = 0
        await analysisWrites
        if (turn !== session || !$('popup').open) return
        updateBadge()
        if (id === 'words') {
            if (analysisChanged && viaTab) {
                query = filter = source = focusTerm = ''
                sort = 'processed'
            }
            analysisChanged = false
            library()
        }
        if (id === 'review') {
            await refresh(false, true)
            if (data.refill.added.length) await reflectReading(data.refill.added, 'learning')
            if (turn!==session || !$('popup').open) return
            updateBadge()
            reviews()
        }
        if (id === 'material') await reading()
        if (id === 'stats') stats()
    }
    async function open(term = '', start='words', current=()=>true) {
        await analysisWrites
        await refresh(true)
        if (!current()) return
        if (analysisChanged && !term) sort = 'processed'
        query = filter = source = ''
        focusTerm = term
        material = null
        selectedTab = 'section'
        dialog('notebook', '个人词库')
        await show(start)
    }
    function goWord(term) {
        query = filter = source = ''
        focusTerm = term
        show('words')
    }
    function score(w) {
        return w.hits * 3 + w.misses * 2 + new Set(examples(w.term).map(e => e.source)).size * 4 + Math.min(w.seen, 10)
    }
    function stateMenu(w, key, redraw) {
        const menu = select(labels,w[key], state => guard(async () => {
            menu.disabled = true
            try {
                await setState([w.term],key,state)
                if (menu.isConnected) redraw(w.term)
            } finally {
                menu.disabled = false
                menu.value = w[key]
            }
        }))
        menu.querySelector('[value=consolidating]').disabled = true
        if (w[key]!=='learning') menu.querySelector('[value=learning]').textContent = '加入学习'
        menu.setAttribute('aria-label',w.term+' 的'+skills[key]+'状态')
        menu.title = '更改'+skills[key]+'状态'
        return menu
    }
    function library() {
        const search = el('input')
        search.type = 'search'
        search.maxLength = 120
        search.placeholder = '筛选词条 · 回车查新词'
        search.value = query
        const list = box('lex-list'), detail = box('lex-detail'), total = muted('')
        const sources = new Set()
        const origin = e => e.places.length ? e.source.split(' · ').slice(0, 2).join(' · ') : e.source
        for (const rows of groups.values()) for (const e of rows) sources.add(origin(e))
        const adjust = () => { focusTerm = ''; list.scrollTop = 0; draw() }
        search.onkeydown = event => {
            if (event.key !== 'Enter' || event.isComposing || !query) return
            const word=search.value.trim()
            if (!/^[a-zA-Z’' -]+$/.test(word)) return
            guard(async()=>{
                const result=await api('query_word',{word})
                await refresh(true)
                if (search.isConnected) goWord(result.term)
            })
        }
        search.oninput = () => { query = search.value.trim().toLowerCase(); adjust() }
        const tabs = box('word-groups')
        tabs.setAttribute('role','group')
        tabs.setAttribute('aria-label','按阅读状态筛选')
        const groupNames = {'':'全部', known:'已掌握', studying:'在学', other:'其他'}
        for (const [key,name] of Object.entries(groupNames)) {
            const item = button('',()=>{
                filter = key
                states.value = key
                adjust()
            })
            item.dataset.group = key
            item.title = key==='studying'?'学习中和巩固中':key==='other'?'未判定、生词和已忽略':name
            item.append(el('span',name),el('b'))
            tabs.append(item)
        }
        const states = select({ '': '全部词汇', studying:'在学（含巩固）', other:'其他阅读状态', saved: '生词本', recommended: '推荐学习', audio: '有原声', listening:'听力在学', ...labels },
            filter, v => { filter = v; adjust() })
        const originMenu = select(Object.fromEntries([['', '全部来源'], ...Array.from(sources, v => [v,v])]),
            source, v => { source = v; adjust() })
        const order = select({processed:'最近处理', recent:'最近查询', frequent:'查询最多', seen:'出现最多', abc:'字母顺序'}, sort,
            v => { sort = v; adjust() })
        order.setAttribute('aria-label','词条排序')
        order.title = '最近处理按首次加入或上次手动更改状态的时间倒序排列'
        states.setAttribute('aria-label','词条筛选')
        const tools = box('lex-tools', tabs, search, box('hub-line', states, originMenu), box('hub-line spread', total, order))
        const main = box('lex-layout', box('lex-side', tools, list), detail)
        content.append(main)
        function draw() {
            const counts = {'':0,known:0,studying:0,other:0}
            const rows = data.words.filter(w => {
                const items = examples(w.term)
                if (source && !items.some(e => origin(e) === source)) return false
                if (query && ![w.term,w.note,...items.flatMap(e => [e.surface,e.source,e.sentence])].some(x => x.toLowerCase().includes(query))) return false
                const group = readingGroup(w.read)
                counts['']++
                counts[group]++
                if (filter && Object.hasOwn(groupNames,filter)) return filter===group
                if (filter === 'recommended' && !(w.read === 'new' && (w.hits >= 2 || w.seen >= 3 || items.length > 1))) return false
                if (filter === 'listening' && !('listen' in w.plans)) return false
                if (filter === 'saved' && (!items.length || ['known','ignored'].includes(w.read))) return false
                if (filter === 'audio' && !items.some(e => e.audio)) return false
                if (filter in labels && filter !== w.read) return false
                return true
            })
            for (const item of tabs.children) {
                const key = item.dataset.group
                item.lastChild.textContent = fmt(counts[key])
                item.setAttribute('aria-pressed', String(key===filter))
            }
            rows.sort((a,b) => filter === 'recommended' ? score(b)-score(a)
                : sort === 'processed' ? (b.processed || 0) - (a.processed || 0)
                : sort === 'frequent' ? b.hits-a.hits : sort === 'seen' ? b.seen-a.seen
                : sort === 'abc' ? a.term.localeCompare(b.term)
                : (b.last || b.created || '').localeCompare(a.last || a.created || '') || (examples(b.term)[0]?.id || 0)-(examples(a.term)[0]?.id || 0))
            total.textContent = fmt(rows.length) + ' 个词条'
            list.replaceChildren()
            const redraw = term => {
                focusTerm = term
                draw()
            }
            const pick = term => {
                focusTerm = term
                for (const b of list.children) b.classList.toggle('chosen', b.dataset.term === term)
                guard(() => profile(detail, wordOf(term), redraw))
            }
            let count = 0
            function more(size=100) {
                const end = Math.min(rows.length, count+size)
                for (; count < end; count++) {
                    const w = rows[count]
                    const row = box('lex-row')
                    row.dataset.term = w.term
                    const open = button('', () => pick(w.term), 'lex-open')
                    const menu = stateMenu(w, 'read', redraw)
                    menu.className = 'chip ' + w.read
                    const activity = w.action==='add' ? '加入' : skills[w.action]+'状态'
                    const info = sort==='processed' && w.processedAt
                        ? activity+' · '+w.processedAt.slice(5,16)
                        : '查过 '+w.hits+' 次　·　'+examples(w.term).length+' 条例句'
                    open.append(el('b',w.term),muted(info+(examples(w.term).some(e=>e.audio) ? '　♫' : '')))
                    if (w.processedAt) open.title = activity+' · '+w.processedAt
                    row.append(open,menu)
                    list.append(row)
                }
                if (count < rows.length) {
                    const next = button('显示更多', () => { next.remove(); more() })
                    list.append(next)
                }
            }
            if (rows.length) {
                const i = rows.findIndex(w => w.term === focusTerm)
                more(Math.max(100,i+1))
                pick(i < 0 ? rows[0].term : focusTerm)
                list.querySelector('.chosen')?.scrollIntoView({block:'nearest'})
            } else {
                detail.replaceChildren(box('hub-empty', title(words.size ? '没有匹配的词条' : '从你在读的书开始'),
                    muted(words.size ? '试试其他筛选条件，或到阅读分析里挑选想学的词。' : '点词查义，原句和听写原声会一起留在这里。也可以先筛选本章高频词。'),
                    button('查看本章词频', () => show('material'), 'filled')))
            }
        }
        draw()
    }

    async function profile(detail, w, redraw) {
        stop()
        const term = w.term
        const rows = examples(term)
        const quick = box('quick-state')
        quick.setAttribute('role','group')
        quick.setAttribute('aria-label','快速更改阅读状态')
        for (const [state,name] of [['known','已掌握'],['learning','在学'],['new','生词']]) {
            const current = w.read===state || (state==='learning' && w.read==='consolidating')
            const change = button(name, async () => {
                if (current) return
                for (const b of quick.children) b.disabled=true
                try {
                    await setState([term],'read',state)
                    if (quick.isConnected) redraw(term)
                } finally { for (const b of quick.children) b.disabled=false }
            })
            change.setAttribute('aria-pressed',String(current))
            change.dataset.group = readingGroup(state)
            change.title = state==='known' ? '标为已掌握并移出生词本' : state==='learning' ? '加入阅读复习' : '放回生词本，暂停阅读复习'
            quick.append(change)
        }
        const head = box('hub-line spread', el('h2',term), quick)
        const counts = box('metrics')
        for (const [n,name] of [[w.hits,'主动查询'],[w.seen,'再次出现'],[rows.length,'原句记录'],[w.reviews,'复习次数']])
            counts.append(box('',el('b',fmt(n)),muted(name)))
        const actions = box('track-pair')
        for (const [key,name] of Object.entries(skills)) {
            const menu = stateMenu(w,key,redraw)
            const due = w.plans[key]
            const line = box('track', box('hub-line spread',el('b',name), menu))
            line.append(muted(due == null ? '未安排复习' : due <= Date.now()/1000 ? '已到期' : '下次 ' + date(due)))
            if (key==='read' && w.paused) line.append(muted('已暂停自动补词，可手动加入学习'))
            if (due == null && w[key]==='learning')
                line.append(button('开始复习',async()=>{await setState([term],key,'learning');redraw(term)}))
            actions.append(line)
        }
        const def = box('definition')
        const note = el('textarea')
        note.placeholder = '记下这个词在原句中的意思，或你容易混淆的用法…'
        note.maxLength = 16000
        note.value = drafts.get(term) ?? w.note
        note.oninput = () => drafts.set(term,note.value)
        const save = button('保存笔记',async () => {
            const body = note.value
            await api('note',{term,body,previous:w.note})
            if (note.value === body) drafts.delete(term)
            w.note = body.trim()
            message('笔记已保存')
        }, 'quiet-action')
        const trace = el('details')
        trace.append(el('summary','查词和复习历史'))
        trace.ontoggle = () => guard(async () => {
            if (!trace.open || trace.children.length > 1) return
            const h = await api('history',{term})
            for (const [stamp,form,src] of h.lookups) trace.append(el('p',stamp+'　'+form+' · '+src))
            for (const [stamp,skill,r] of h.reviews) trace.append(el('p',stamp+'　'+skills[skill]+' · '+ratings[r]))
            for (const [src,n] of h.seen) trace.append(el('p',src+'　出现 '+n+' 次'))
            if (trace.children.length===1) trace.append(el('p','暂无新记录，旧收藏保留原句和收藏时间。'))
        })
        const facts = el('details')
        facts.append(el('summary','查看完整词典与发音'), def)
        const short = box('short-meaning')
        const timeline = box('examples-log')
        detail.replaceChildren(head,short,counts,actions,trace,facts,timeline,box('hub-line spread',title('我的笔记'),save),note)
        detail.scrollTop = 0
        if (rows.length) timeline.append(title('我遇到的原句'))
        for (const e of rows) {
            const line = box('origin', muted(e.source + '　·　' + e.created.slice(0,10)))
            if (e.sentence) line.append(sentence(e))
            if (e.audio) line.append(button('▷ 播放原声', () => sound(e), 'audio-cue'))
            if (gameOrigin && e.sentence && !e.places.length && !e.source.startsWith('阅读 · '))
                line.append(button('在听写字幕中回看',()=>gameOrigin(e.id)))
            e.places.forEach((p,i)=>line.append(button('回到原文' + (e.places.length>1? ' '+(i+1):''),()=>jump(p,e))))
            timeline.append(line)
        }
        const quotes = [...new Set(rows.map(e=>e.sentence).filter(Boolean))].slice(0,3)
        if (quotes.length) {
            const question = quotes.length>1 ? '对比选词在各句的具体含义和搭配，指出异同，并给一道辨析题。' : '解释选词在原句中的含义，指出关键语境线索，再出一道相似语境的练习题。'
            const context = quotes.map((s,i)=>(i+1)+'. '+s.slice(0,1300)).join('\n')
            const panel = el('details')
            panel.append(el('summary',quotes.length>1?'AI 对比原句用法':'AI 语境释义与练习'),
                el('p','将发送以下原句、选词及问题。点击下方按钮后才会调用已配置的服务。'),
                el('p',context+'\n'+question,'answer-text'))
            const send = button('发送给 AI',async()=>{
                send.disabled=true
                try {
                    const answer=await api('ask',{quote:term,context,question,history:[]})
                    const use=button('添加到笔记草稿',()=>{
                        const next=[note.value,answer].filter(Boolean).join('\n\n')
                        if(next.length>note.maxLength) return message('笔记过长，请先整理')
                        note.value=next
                        note.oninput()
                        use.disabled=true
                        note.focus()
                    },'quiet-action')
                    send.replaceWith(el('div',answer,'answer-text'),use)
                } finally {send.disabled=false}
            },'quiet-action')
            panel.append(send)
            timeline.append(panel)
        }
        const d = await api('lookup',{word:term, historyIds:rows.slice(0,150).map(e=>e.id)})
        if (!head.isConnected) return
        short.append(el('div',d.meaning?.split('\n').slice(0,3).join('\n') || '暂无离线释义'))
        const play = button('▷ '+(d.phonetic ? '/'+d.phonetic+'/' : '发音'),()=>sound(null,term,d.voices),'audio-cue')
        head.firstChild.after(play)
        renderDictionary(def,{...d,surface:term},api,button)
        if (d.frequency) short.append(muted(d.frequency))
        if (d.sources.some(s=>s.code==='oald9')) {
            const add = text => {
                const next = [note.value,text].filter(Boolean).join('\n\n')
                if (next.length>note.maxLength) throw Error('笔记过长，请先整理')
                note.value = next
                note.oninput()
                note.focus()
            }
            const lines = timeline.querySelectorAll('.origin')
            rows.forEach((e,i)=>{
                if (e.sentence) lines[i].append(senseControl(api,button,e.surface,e.sentence,add,'确认并加入草稿',{
                    game:!e.source.startsWith('阅读 · '), initial:d.historySenses?.[e.id]
                }))
            })
        }
    }
    function sentence(e) {
        const p = el('p','','original')
        const i = e.sentence.toLowerCase().replaceAll('’',"'").indexOf(e.surface.toLowerCase().replaceAll('’',"'"))
        if (i<0) p.textContent = e.sentence
        else p.append(e.sentence.slice(0,i),el('mark',e.sentence.slice(i,i+e.surface.length)),e.sentence.slice(i+e.surface.length))
        return p
    }
    function refillPanel() {
        const { enabled, active, threshold, today } = data.refill
        const target = data.limits.fresh
        const toggle = button(enabled ? '关闭自动补词' : '开启自动补词', async () => {
            toggle.disabled = true
            try {
                await api('autofill', { enabled: !enabled })
                if (toggle.isConnected) await show('review')
            } finally { toggle.disabled = false }
        }, 'quiet-action')
        const panel = box('refill', box('hub-line spread', el('b','阅读自动补词'), toggle))
        const policy = !enabled ? '已关闭，已安排的卡片会保留。'
            : !target ? '新卡上限为 0，暂不补词。'
            : '学习中 '+active+' 个，降到 '+threshold+' 个或更少时，最多补到 '+target+' 个。巩固中的词仍显示蓝色。'
        panel.append(muted(policy))
        if (enabled && target) panel.append(muted('进入本页时先给到期卡和已安排的新卡留位，再按词频、查词和遇见次数挑选。'))
        if (today.length) {
            const details = el('details')
            const links = box('hub-line')
            for (const term of today) links.append(button(term,()=>goWord(term),'quiet-action'))
            details.append(el('summary','今天自动加入 '+today.length+' 个词'), links)
            panel.append(details)
        }
        return panel
    }
    function reviews() {
        const area = box('hub-area')
        const l = data.limits
        area.append(title('今日复习'), muted('已完成 '+l.done+' 次，含新卡 '+l.started+' 张。先复习到期卡片，每组最多 10 张。'))
        const choices = box('review-choices')
        for (const [skill,name,description] of [['read','看词回忆','先看英文，再回忆词义'],['context','原句回忆','结合收藏的语境理解选词'],['listen','听音辨义','优先播放听写原声']]) {
            const queue = data.queue.filter(c => c.skill === (skill === 'listen' ? 'listen' : 'read')
                && (skill!=='context' || examples(c.term).some(e=>e.sentence)))
            const b = button('',()=>round(queue.slice(0,10),skill),'review-option')
            b.append(el('b',name),muted(description),el('strong',queue.length ? '开始 '+Math.min(10,queue.length)+' 张  →' : '暂无待复习卡片'))
            b.disabled = !queue.length
            choices.append(b)
        }
        area.append(choices,muted('看词和原句共用阅读进度，原句模式只显示有例句的词。听力单独安排。'))
        area.append(refillPanel())
        const candidates = data.words.filter(w=>w.read==='new' && !('read' in w.plans)).sort((a,b)=>score(b)-score(a))
        const suggest = box('suggestions', box('hub-line spread',title('手动挑选'),button('查看全部',()=>{query=source=focusTerm='';filter='saved';return show('words')})))
        if (!candidates.length) suggest.append(muted('词条详情里可以单独加入阅读或听力计划。'))
        for (const w of candidates.slice(0,6)) {
            const row = box('hub-line',button(w.term,()=>goWord(w.term),'word-link'),muted('查过 '+w.hits+' 次 · '+examples(w.term).length+' 条例句'))
            for (const [key,name] of Object.entries(skills)) {
                if (!(key in w.plans) && !['known','ignored'].includes(w[key]))
                    row.append(button('＋ '+name,async()=>{await setState([w.term],key,'learning'); await show('review')},'quiet-action'))
            }
            suggest.append(row)
        }
        const input = (n,min) => Object.assign(el('input'),{type:'number',min,max:500,value:n})
        const fresh = input(l.fresh,0), total=input(l.total,1)
        area.append(suggest,title('每日上限'),box('hub-line','新卡',fresh,'总次数',total,button('保存',async()=>{
            await api('limits',{fresh:fresh.valueAsNumber,total:total.valueAsNumber})
            await show('review')
        },'quiet-action')),muted('已到期 '+data.due+' 张，今天还可安排 '+data.queue.length+' 张。达到上限可明天继续。'))
        content.append(area)
    }
    async function round(cards, mode, index=0, previous='') {
        stop()
        const active = ++session
        const card = cards[index]
        if (!card) {
            await show('review')
            message('本组已完成 · '+previous)
            return
        }
        const { term,skill } = card
        const w = wordOf(term)
        const rows = examples(term).filter(e=>mode==='listen'? e.audio : e.sentence)
        const e = rows.length ? rows[w.reviews % rows.length] : null
        const board = box('round')
        const leave = button('结束本组',()=>show('review'))
        const heading = box('hub-line spread',muted(skills[skill]+'　'+(index+1)+' / '+cards.length),muted(previous),leave)
        const area = box('hub-area',heading,board)
        content.replaceChildren(area)
        content.scrollTop = 0
        const d = await api('lookup',{word:term})
        if (active !== session) return
        const play = button(mode==='listen' && e ? '▷ 播放听写原声' : '▷ 听发音',
            ()=>sound(mode==='listen'? e:null,term,d.voices),'audio-cue')
        if (mode === 'listen') board.append(title('听一听，能辨认出这个词吗？'),play)
        else if (mode==='context' && e) board.append(muted(e.source),sentence(e))
        else board.append(el('h2',term))
        const reveal = button('显示答案',()=>{
            reveal.remove()
            if (mode==='listen' || (mode==='context' && e)) board.append(el('h2',term))
            else board.append(play)
            if (e && mode!=='context') board.append(sentence(e))
            if (d.phonetic) board.append(muted('/'+d.phonetic+'/'))
            board.append(el('div',d.meaning || '暂无离线释义','answer-text'))
            if (w.note) board.append(el('p',w.note,'answer-text'))
            const actions = box('rates')
            for(let r=1;r<=4;r++) actions.append(button(ratings[r],async()=>{
                for (const b of actions.children) b.disabled=true
                try {
                    const due=await api('grade',{...card,rating:r})
                    if (active===session) await round(cards,mode,index+1,term+' 下次 '+date(due))
                } finally { for (const b of actions.children) b.disabled=false }
            }))
            board.append(actions)
            actions.scrollIntoView({block:'nearest'})
        },'filled')
        board.append(reveal)
        if (mode==='listen') await guard(()=>sound(e,term,d.voices))
    }

    function stats() {
        const area = box('hub-area')
        const sum = key=>data.words.reduce((a,w)=>a+w[key],0)
        const count = key=>data.words.filter(w=>w[key]==='known').length
        const totals = box('metrics')
        for (const [n,name] of [[count('read'),'阅读掌握'],[count('listen'),'听力掌握'],[sum('hits'),'主动查词'],[sum('reviews'),'累计复习']])
            totals.append(box('',el('b',fmt(n)),muted(name)))
        area.append(title('学习记录'),totals,muted('仅统计本地已记录的数据。旧收藏不补算查词次数。'),title('近七天复习'))
        const high = Math.max(1,...data.daily.map(d=>d[1]))
        for(let i=6;i>=0;i--) {
            const date = new Date()
            date.setDate(date.getDate()-i)
            const key=[date.getFullYear(),date.getMonth()+1,date.getDate()].map(n=>String(n).padStart(2,'0')).join('-')
            const [,n,correct]=data.daily.find(d=>d[0]===key)||[key,0,0]
            const bar = el('progress')
            bar.max=high
            bar.value=n
            area.append(box('hub-line day',muted(key.slice(5)),bar,muted(n ? correct+' / '+n+' 次记得或简单':'未复习')))
        }
        area.append(title('反复查询'))
        const top = data.words.filter(w=>w.hits>=2).sort((a,b)=>b.hits-a.hits).slice(0,10)
        if (!top.length) area.append(muted('有重复查询后会显示在这里。'))
        for(const w of top) area.append(box('hub-line',button(w.term,()=>goWord(w.term),'word-link'),muted('查过 '+w.hits+' 次'),chip(w.read)))
        const gap=data.words.filter(w=>w.read==='known' && ['new','learning','consolidating'].includes(w.listen))
        area.append(title('阅读已掌握，听力待巩固'))
        if (!gap.length) area.append(muted('尚未测试的听力不会被算作薄弱项。'))
        const links=box('hub-line')
        for(const w of gap.slice(0,30)) links.append(button(w.term,()=>goWord(w.term),'quiet-action'))
        area.append(links)
        content.append(area)
    }
    function scanPanel(area,book,analysis,turn) {
        let busy=false, stopped=false
        const panel=el('details')
        const selectScope=select({learning:'已查生词和在学词',all:'全部多义词'},'learning',()=>{})
        const state=muted('只用本地 4B，已缓存的语境直接跳过。全书扫描可能耗时较长。')
        const preview=box('scan-preview')
        const start=button('开始本地选义',async()=>{
            if(busy) {
                stopped=true
                start.disabled=true
                state.textContent='当前小批次完成后停止，结果会保留。'
                return
            }
            const wanted=selectScope.value==='all'?null:new Set([...analysis.lemmas]
                .filter(([,term])=>['new','learning','consolidating'].includes(wordOf(term).read)).map(([form])=>form))
            if(wanted && !wanted.size) {
                state.textContent='这部分没有已查生词或在学词。可切换到全部多义词。'
                return
            }
            busy=true
            stopped=false
            selectScope.disabled=true
            start.textContent='停止扫描'
            state.textContent='正在本地分析，首次加载需要几秒…'
            preview.replaceChildren()
            const active=()=>session===turn && !stopped
            const describe=t=>'本地新选 '+fmt(t.inferred)+' · 复用本地 '+fmt(t.local-t.inferred)+' · API 缓存 '+fmt(t.api)+' · 已确认 '+fmt(t.manual)+' · 跳过 '+fmt(t.skip)
            const progress=(t,n,count,examples)=>{
                if(!active()) return
                state.textContent='第 '+n+' / '+count+' 节 · '+describe(t)
                if(examples.length) preview.replaceChildren(...examples.map(([word,sentence,label,choice])=>
                    box('origin',el('b',word+' · '+label+' · '+choice),el('div',sentence,'original'))))
            }
            try {
                const t=await scanSenses(book,getView(),analysis.scope,api,wanted,active,progress)
                state.textContent=stopped?'已停止。下次扫描会复用已有结果。':'完成 · '+describe(t)
            } catch(e) {
                state.textContent='已中断，已完成的结果仍保留。'+(e.message||e)
            } finally {
                busy=selectScope.disabled=start.disabled=false
                start.textContent='开始本地选义'
            }
        },'quiet-action')
        panel.append(el('summary','批量语境选义 · 仅本地'),box('hub-line',selectScope,start),state,preview)
        area.append(panel)
    }
    async function reading() {
        const book = getBook()
        const ranks = {bnc:'BNC 前一万名',frq:'FRQ 前一万名',oxford:'牛津核心词'}
        if (!book && ['section','book'].includes(selectedTab)) selectedTab = 'basic'
        const ranked = Object.hasOwn(ranks,selectedTab)
        const active = session
        const checklist = ranked || ['basic','custom'].includes(selectedTab)
        const head = box('hub-line spread',title(checklist?'基础词汇筛选':book.title))
        const area = box('hub-area',head)
        const check=el('input')
        check.type='checkbox'
        check.dataset.wordColors=''
        check.checked=colorsOn()
        check.onchange=()=>{
            setColors(check.checked)
            previewPage(getView(),book,api,false)
        }
        const toggle=el('label')
        toggle.append(check,' 正文按阅读状态着色')
        if (book) head.append(toggle)
        const options=box('hub-line')
        for (const [scope,name] of [['section',book?.book.pdf?'当前页':'当前章节'],['book','整本书'],['basic','基础词表']]) {
            if (!book && scope!=='basic') continue
            options.append(button(name,async()=>{selectedTab=scope;await show('material')},scope===selectedTab?'filled':'quiet-action'))
        }
        const rankMenu = select({'':'词频与核心词表',...ranks}, ranked?selectedTab:'', v=>{
            if(v) guard(async()=>{selectedTab=v;await show('material')})
        })
        rankMenu.setAttribute('aria-label','词频与核心词表')
        rankMenu.options[0].disabled = true
        options.append(rankMenu)
        const file = el('input')
        file.type='file'
        file.accept='.txt'
        file.hidden=true
        file.onchange=()=>guard(async()=>{
            const item=file.files[0]
            if(!item) return
            if(item.size>2*1024*1024) throw Error('请使用 2 MB 以内的 UTF-8 纯英文词表')
            custom=await item.text()
            selectedTab='custom'
            material=null
            await show('material')
        })
        options.append(file,button('本地词表 TXT',()=>file.click(),selectedTab==='custom'?'filled':'quiet-action'))
        const status=muted('正在本地分析…')
        area.append(options,status)
        content.append(area)
        if (material?.scope!==selectedTab) {
            const scope = selectedTab
            const entries = ranked && await api('frequency',{group:scope})
            const result=ranked ? {scope,total:entries.length,rows:entries.map(([t])=>[t,1]),ranks:new Map(entries)}
                : await analyze(book,getView(),api,selectedTab,
                s=>{status.textContent=s},()=>session===active,custom)
            if (session!==active || !result) return
            material=result
        }
        const { rows, total }=material
        if (!total) { status.textContent='这里没有可分析的英文单词。'; return }
        if (!checklist) scanPanel(area,book,material,active)
        const summary=box('metrics'), choices=box('hub-line'), list=box('frequency')
        area.append(summary,muted(ranked?'来源为 ECDICT。常见词形合并后取最高名次，序号可能跳过。自测只记录实际作答的词。':checklist?'只提取英文单词，归并常见词形。自测只标记抽到的词，不推算总词汇量。':'按正文出现次数计算覆盖率。已掌握和已忽略的词显示为黑色（夜间为浅白），在学词显示为蓝色，其余词显示为紫色。忽略的词不计入已掌握。'),choices,list)
        let group='todo', offset=0
        const menu = select({todo:'待筛选',known:'已掌握',studying:'在学（含巩固）',other:'其他（含忽略）',unknown:'未判定',new:'生词',ignored:'已忽略',all:'全部词'},group,
            v=>{group=v;offset=0;draw()})
        const batch=button('本页未判定词标为认识',async()=>{
            const terms=currentRows.filter(([t])=>wordOf(t).read==='unknown').map(([t])=>t)
            if (!terms.length) return
            if (batch.dataset.ready!==terms.join('|')) {
                batch.dataset.ready=terms.join('|')
                batch.textContent='确认标记 '+terms.length+' 个词'
                return
            }
            await markAnalysis(terms,'known')
            if (list.isConnected) draw()
        },'quiet-action')
        const test = button('快速自测',()=>placement(rows),'quiet-action')
        choices.append(menu,batch,test)
        let currentRows=[]
        const pendingNew = w => w.read==='new' && !w.confirmedNew
        const analysisChip = term => {
            const w = wordOf(term)
            return pendingNew(w) ? el('span','已查待确认','chip new') : chip(w.read)
        }
        const draw = () => {
            const level=t=>wordOf(t).read
            const unknown=rows.filter(([t])=>level(t)==='unknown')
            const known=rows.reduce((n,[t,c])=>n+(level(t)==='known'?c:0),0)
            const todo=rows.filter(([t])=>{
                const w=wordOf(t)
                return w.read==='unknown' || pendingNew(w)
            })
            const frequent=todo.slice(0,50).reduce((n,[,c])=>n+c,0)
            status.textContent='共 '+fmt(total)+' 词次 · '+fmt(rows.length)+' 个词条。待筛选的前 '+Math.min(todo.length,50)+' 个高频词占正文 '+(frequent*100/total).toFixed(1)+'%。'
            if(checklist) status.textContent=(ranked?ranks[selectedTab]+' · ':selectedTab==='basic'?'入门自查清单，按主题整理。':'本次导入的本地词表。')+'共 '+fmt(total)+' 个词条。'
            summary.replaceChildren()
            for(const [v,k] of [[(known*100/total).toFixed(1)+'%',checklist?'已掌握比例':'掌握覆盖率'],[fmt(unknown.length),'未判定'],[fmt(todo.length-unknown.length),'已查待确认'],[fmt(rows.length-todo.length),'已处理']])
                summary.append(box('',el('b',v),muted(k)))
            const filtered=group==='todo'?todo:group==='all'?rows:rows.filter(([t])=>level(t)===group || readingGroup(level(t))===group)
            if(offset>=filtered.length) offset=Math.max(0,offset-20)
            currentRows=filtered.slice(offset,offset+20)
            batch.disabled=!currentRows.some(([t])=>level(t)==='unknown')
            batch.dataset.ready=''
            batch.textContent='本页未判定词标为认识'
            list.replaceChildren()
            if(!filtered.length) list.append(muted('已筛选完毕，可切换到全部词。'))
            for (const [term,count] of currentRows) {
                const row=box('hub-line',button(term,async()=>{
                    if (words.has(term)) return goWord(term)
                    const d=await processAnalysis(async () => {
                        const result=await api('query_word',{word:term})
                        await refresh(true)
                        return result
                    })
                    if (!row.isConnected) return
                    const tag=row.querySelector('.chip')
                    tag.replaceWith(analysisChip(term))
                    row.append(el('div',d.meaning||'暂无释义','meaning-line'))
                },'word-link'),muted(material.ranks?.get(term)?'#'+fmt(material.ranks.get(term)):checklist?'':fmt(count)+' 次'),analysisChip(term))
                for (const [state,text] of [['known','认识'],['new','生词'],['learning','学习'],['ignored','忽略']]) {
                    const b=button(text,async()=>{
                        b.disabled=true
                        try {await markAnalysis([term],state);if (list.isConnected) draw()} finally {b.disabled=false}
                    })
                    b.disabled=level(term)===state && !pendingNew(wordOf(term))
                    if (state==='new') b.title='确认生词并移出待筛选，按自动补词设置安排学习'
                    if (state==='learning') b.title='立即加入阅读复习'
                    row.append(b)
                }
                list.append(row)
            }
            const prev=button('上一页',()=>{offset-=20;draw();content.scrollTop=0})
            const next=button('下一页',()=>{offset+=20;draw();content.scrollTop=0})
            prev.disabled=!offset
            next.disabled=offset+20>=filtered.length
            list.append(box('hub-line spread',prev,muted('共 '+fmt(filtered.length)+' 词'),next))
        }
        draw()
    }
    function placement(rows) {
        // Sample across the ordered list without changing untested words.
        const pool=rows.filter(([t])=>wordOf(t).read==='unknown')
        if (!pool.length) return message('没有尚未判定的词')
        const size=Math.min(20,pool.length)
        const sample=Array.from({length:size},(_,i)=>pool[Math.floor((i+Math.random())*pool.length/size)][0])
        const area=box('hub-area')
        content.replaceChildren(area)
        content.scrollTop=0
        let index=0, known=0
        const next=async()=>{
            const term=sample[index]
            area.replaceChildren(box('hub-line spread',title('本材料快速自测'),button('返回分析',()=>show('material'))))
            if(!term) {
                area.append(title('本组认识 '+known+' / '+size+' 个词'),muted('结果只用于本次抽样，其他词保持未判定。'))
                return
            }
            const card=box('round',muted((index+1)+' / '+size+'　先回想含义，再核对释义'),el('h2',term))
            area.append(card)
            const reveal=button('核对释义', async()=>{
                const d=await api('lookup',{word:term})
                reveal.remove()
                card.append(el('div',d.meaning||'本地词典未收录','answer-text'))
                const actions=box('hub-line')
                for(const [k,text] of [['new','不认识'],['skip','跳过'],['known','认识']]) {
                    actions.append(button(text,async()=>{
                        for(const b of actions.children)b.disabled=true
                        if(k!=='skip') await markAnalysis([term],k)
                        if(k==='known')known++
                        index++
                        await next()
                    },'quiet-action'))
                }
                card.append(actions)
            },'filled')
            card.append(reveal)
        }
        next()
    }
    return open
}
