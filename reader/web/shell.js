import { createGame } from './game.js'

const $ = id => document.getElementById(id)
const icons = {
    home:'M3 10l9-7 9 7v10h-6v-7H9v7H3z',
    game:'M3 10v4m4-8v12m5-15v18m5-14v10m4-7v4',
    reader:'M12 6Q8 3 2 5v14q6-2 10 1 4-3 10-1V5q-6-2-10 1v14',
    words:'M4 4h16v16H4zM8 4v16m4-11h5m-5 4h3',
    review:'M4 7a9 9 0 1 1-1 8M4 3v5h5m-1 4 3 3 5-6',
    prefs:'M3 7h5m4 0h9M3 17h9m4 0h5M8 5h4v4H8zM12 15h4v4h-4z',
}
export function createShell({api,button,guard,message,notebook,book,library,savedGame,panel,refreshReader,refreshInfo}) {
    const body = document.body
    const routes = { home:'首页',game:'听写字幕',reader:'阅读',words:'个人词库',review:'今日复习',prefs:'设置' }
    const game = createGame({api,button,guard,message,refreshInfo,profile:term=>go('words',term)})
    let generation=0, previous='shelf'
    const inCenter = key => key==='words'||key==='review'
    const logo=document.querySelector('header .brand')
    $('logo').append(logo)
    for (const [key,label] of Object.entries(routes)) {
        const item=button('',()=>navigate(key))
        item.title=label
        item.setAttribute('aria-label',label)
        item.dataset.route=key
        item.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="'+icons[key]+'"/></svg><span>'+label+'</span>'
        $('routes').append(item)
    }
    let showPanel=true
    $('focusReading').hidden=false
    $('focusReading').onclick=()=>{
        const focus=body.classList.toggle('immersive')
        if(focus)showPanel=!document.querySelector('aside').hidden
        panel(focus?false:showPanel)
        $('focusReading').title=focus?'退出沉浸阅读 · Esc':'沉浸阅读'
        $('focusReading').setAttribute('aria-pressed',String(focus))
    }
    $('rail').hidden=false
    body.classList.toggle('slim',localStorage.compactRail==='yes')
    $('slim').onclick=()=>{
        localStorage.compactRail=body.classList.toggle('slim')?'yes':'no'
    }
    function active(key) {
        for(const b of $('routes').children) {
            if(b.dataset.route===key)b.setAttribute('aria-current','page')
            else b.removeAttribute('aria-current')
        }
    }
    function syncTab(tab) {
        if(!inCenter(body.dataset.view))return
        const key=tab==='review'?'review':'words'
        body.dataset.view=key
        active(key)
        $('heading').textContent=routes[key]
    }
    async function home(turn) {
        const meta=book()
        $('today').textContent=new Date().toLocaleDateString('zh-CN',{month:'long',day:'numeric',weekday:'long'})
        $('homeTitle').textContent=meta?.title||'我的书架'
        $('homeChapter').textContent=meta ? [meta.percent,meta.chapter].filter(Boolean).join('　·　') : '导入 PDF、EPUB、TXT，或粘贴英文'
        $('resume').textContent=meta?'继续阅读　→':'前往书架　→'
        $('resume').onclick=()=>guard(meta?library.resume:()=>go('shelf'))
        const archive=savedGame()
        const launch=document.querySelector('.session-row button')
        if(archive && !game.hasSession()){
            $('gameHeading').textContent='最近收藏的字幕'
            $('recentCaption').textContent=archive.sentence
            launch.textContent='回看原句　→'
            launch.onclick=()=>guard(()=>go('game',archive.id))
        }else{
            launch.textContent='打开听写　→'
            launch.onclick=()=>guard(()=>go('game'))
        }
        const data=await api('study')
        if(turn!==generation)return
        $('dueCount').textContent=data.queue.length+data.refill.pending
        $('dueSummary').textContent='今天已完成 '+data.limits.done+' 次'+(data.refill.pending?'，可补 '+data.refill.pending+' 个生词':'')
        const recent=data.words.sort((a,b)=>(b.processed||0)-(a.processed||0)).slice(0,5)
        const list=$('homeWords')
        list.replaceChildren()
        const labels={known:'已掌握',new:'生词',learning:'学习中',consolidating:'巩固中',unknown:'未判定',ignored:'忽略'}
        for(const w of recent){
            const row=button('',()=>go('words',w.term))
            const term=document.createElement('b'), chip=document.createElement('span'),time=document.createElement('small')
            term.textContent=w.term
            chip.className='chip '+w.read
            chip.textContent=labels[w.read]
            time.textContent=w.processedAt?.slice(5,16)||''
            row.append(term,chip,time)
            list.append(row)
        }
        if(!recent.length)list.append(button('去阅读，点词查义后会在这里看到记录　→',()=>go('shelf')))
    }
    // The public reading destination is the shelf. Only a chosen book opens the text.
    const navigate = key => go(key==='reader'?'shelf':key)
    async function go(key,term='') {
        if(key!=='shelf'&&!Object.hasOwn(routes,key))return
        const turn=++generation
        const old=body.dataset.view
        if(old==='reader' && key!=='reader' && body.classList.contains('immersive'))$('focusReading').click()
        if(key===old&&!term&&['reader','prefs'].includes(key))return
        if(inCenter(key)&&inCenter(old)&&$('popup').open&&!term) {
            $('notebook').querySelector('[data-tab="'+key+'"]').click()
            return
        }
        if(old&&!inCenter(old))previous=old
        body.dataset.view=key
        if($('popup').open)$('popup').close()
        $('workspace').hidden=!['home','prefs','game','shelf'].includes(key)
        $('library').hidden=key!=='shelf'
        for(const name of ['home','prefs','game'])$(name+'Page').hidden=name!==key
        document.querySelector('main').inert=key!=='reader'
        document.querySelector('header').inert=key!=='reader'
        active(key==='shelf'?'reader':key)
        if(key==='shelf')library.show()
        if(key==='home')await home(turn)
        if(key==='game')await game.enter(term)
        if(key==='reader')await refreshReader()
        if(inCenter(key))await notebook(term,key,()=>turn===generation)
    }
    $('popup').addEventListener('close',()=>{
        if(!$('popup').open && inCenter(body.dataset.view))guard(()=>go(previous))
    })
    for(const b of document.querySelectorAll('[data-to]'))b.onclick=()=>guard(()=>go(b.dataset.to))
    for(const b of document.querySelectorAll('[data-config]'))b.onclick=()=>guard(()=>game.configure(b.dataset.config))
    document.querySelector('[data-do=font]').onclick=()=>$('font').click()
    return {go,navigate,syncTab}
}
