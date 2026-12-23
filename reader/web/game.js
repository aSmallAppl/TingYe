import {renderDictionary} from './dictionary.js'
import {chatModel} from './chat-model.js'
const $=id=>document.getElementById(id)
const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms))

export function createGame({api,button,guard,message,refreshInfo,profile}) {
    let data, timer, current, pending=false, connected=false, lookupId=0, series=Promise.resolve()
    const chats=new Map()
    const meter=$('meter')
    for(let n=0;n<16;n++)meter.append(document.createElement('i'))
    function rpc(op,params={}) {
        const result=series.then(async()=>{
            const res=await window.__TAURI_INTERNALS__.invoke('game',{request:{
                op,signature:data?.signature,sources:data?.discovering||!data,...params,
            }})
            if(!res)throw Error('听写服务已退出，重新进入「听写字幕」可连接')
            if(res.error)throw Error(res.error)
            return res.value
        })
        series=result.catch(()=>{})
        return result
    }
    function schedule(){
        clearTimeout(timer)
        if(!connected)return
        const active=document.body.dataset.view==='game'
        if(!active&&!data.running&&!data.settings&&!data.discovering)return
        timer=setTimeout(async()=>{
            try {await command('poll')}
            catch(e) {
                connected=false
                $('liveBadge').hidden=true
                $('capture').disabled=true
                $('engineError').hidden=false
                $('engineError').textContent=e.message
                message(e.message)
            }
        },data.settings?450:!active?1800:data.running||data.discovering?260:1200)
    }
    function conversation(){
        const key=JSON.stringify([data.signature[0],data.source,data.text])
        if(!chats.has(key)){
            chats.set(key,[])
            if(chats.size>100)chats.delete(chats.keys().next().value)
        }
        return chats.get(key)
    }
    function answers(){
        chatModel($('gameChatModel'),data.chatMenu,conversation(),pending)
        const box=$('gameAnswers')
        box.replaceChildren()
        for(const [q,word,a] of conversation()){
            const title=document.createElement('b'),reply=document.createElement('p')
            title.textContent=(word?word+' · ':'')+q
            reply.textContent=a
            box.append(title,reply)
        }
    }
    function line(){
        current=null
        lookupId++
        $('gameWord').hidden=true
        $('gameDictionary').replaceChildren()
        $('fixForm').hidden=true
        const text=$('liveText')
        text.hidden=false
        text.replaceChildren()
        if(!data.text)text.textContent='正在等候下一句语音…'
        else for(const s of data.text.split(/([A-Za-z]+(?:['’-][A-Za-z]+)*)/)){
            if(!s)continue
            if(/^[A-Za-z]/.test(s)){
                const part=document.createElement('span')
                part.textContent=s
                text.append(part)
            }else text.append(s)
        }
        answers()
    }
    function render(next) {
        const old=data
        data=next
        const src=$('audioSource')
        if (data.running && !old?.running) {
            const launch=document.querySelector('.session-row button')
            launch.textContent='打开听写　→'
            launch.onclick=()=>document.querySelector('[data-route=game]').click()
        }
        if(data.sources){
            const before=Number(src.value)
            src.replaceChildren(...data.sources.map(([id,label])=>new Option(label,id??0)))
            src.value=String(before&&data.sources.some(([id])=>id===before)?before:data.running?data.selected:0)
            src.onchange()
        }
        const busy=data.running||data.discovering||data.stopping
        src.disabled=$('pid').disabled=$('rescan').disabled=busy
        $('capture').disabled=data.stopping||data.discovering
        $('capture').textContent=data.stopping?'停止中…':data.running?'停止听写':'开始听写'
        $('capture').classList.toggle('stop',data.running)
        $('floating').checked=data.overlay
        $('liveBadge').hidden=!data.running
        $('engineLabel').textContent=data.model+' · '+data.device.toUpperCase()
        $('gameStatus').textContent=data.status
        $('gameStamp').textContent=data.source+'　'+data.tag
        $('pin').textContent=data.locked?'跟随实时':'锁定本句'
        $('fix').disabled=$('pin').disabled=$('playLine').disabled=!data.text
        $('playLine').lastChild.textContent=data.clip?'原声':'朗读'
        $('listenBack').disabled=!data.recent
        $('speed').value=data.speed
        $('stopSound').hidden=!data.sound
        $('overlayStudy').disabled=!data.running&&!data.signature[1]&&data.signature[1]!==0
        $('overlayStudy').textContent=data.mode==='study'?'返回实时字幕':'悬浮窗学习'
        $('engineError').textContent=data.error||(data.blocked.length?'快捷键已被占用 · Ctrl + Alt + '+data.blocked.join(' / '):'')
        $('engineError').hidden=!$('engineError').textContent
        $('gameHeading').textContent=data.running?'正在听写':data.signature[1]!=null?'上次听写':'听写字幕'
        if (data.lines?.length) $('recentCaption').textContent=data.lines[0].text
        else if (data.lines) $('recentCaption').textContent=data.running?'正在等候第一句语音…':'实时听写应用音频，回放原声，点词查义'
        $('gamePolicy').textContent=data.api?'提问会发送本句、选词与最近两轮对话。':'请先在「设置 → 分任务模型」配置 API。'
        data.level.forEach((v,i)=>meter.children[i].style.height=(3+19*v)+'px')
        if(data.lines){
            const list=$('lineHistory')
            list.replaceChildren()
            $('lineCount').textContent=data.lines.length+' 句'
            for(const entry of data.lines){
                const row=button('',()=>command('select',{id:entry.id,run:next.signature[0]}))
                const stamp=document.createElement('small'),quote=document.createElement('span')
                stamp.textContent=entry.stamp
                quote.textContent=entry.text
                row.append(stamp,quote)
                list.append(row)
            }
            if(!list.children.length)list.textContent='选择应用窗口开始听写，也可以先试试内置示例。'
        }
        if(!old||old.revision!==next.revision)line()
        if(old?.settings&&!data.settings){
            chats.clear()
            answers()
            guard(refreshInfo)
        }
    }
    async function command(op,params={}){
        const result=await rpc(op,{revision:data?.revision,...params})
        connected=true
        render(result)
        schedule()
    }
    const on=(id,fn)=>$(id).onclick=()=>guard(fn)
    $('audioSource').onchange=()=>{$('pid').hidden=$('audioSource').value!=='-2'}
    on('rescan',()=>command('sources'))
    on('capture',async()=>{
        const pid=Number($('pid').hidden?$('audioSource').value:$('pid').value)
        if(!data.running&&!pid)return message('请先选择应用窗口、示例或输入 PID')
        $('capture').disabled=true
        try {await command(data.running?'stop':'start',{pid})}
        finally {$('capture').disabled=!!data.stopping}
    })
    for (const [id,op] of Object.entries({playLine:'play',pin:'pin',listenBack:'recent',stopSound:'silence',overlayStudy:'study'}))
        on(id,()=>command(op))
    $('speed').onchange=()=>guard(()=>command('speed',{value:$('speed').value}))
    $('floating').onchange=()=>guard(()=>command('overlay',{value:$('floating').checked}))
    const edit=value=>{
        $('liveText').hidden=value
        $('fixForm').hidden=!value
    }
    on('fix',async()=>{
        if(!data.locked)await command('pin')
        $('fixText').value=data.text
        edit(true)
        $('fixText').focus()
    })
    on('fixCancel',()=>edit(false))
    on('fixOK',()=>command('correct',{text:$('fixText').value}))
    on('gameProfile',()=>profile(current.term))
    function renderState(item){
        const states=$('gameStates')
        states.replaceChildren()
        for(const [state,label] of [['known','已掌握'],['learning','在学'],['new','生词']]){
            const b=button(label,async()=>{
                b.disabled=true
                try{
                    await api('states',{terms:[item.term],skill:'read',state,collect:state==='new'})
                    item.readState=state
                    if(current===item)renderState(item)
                } finally {b.disabled=false}
            })
            const checked=state===item.readState||(state==='learning'&&item.readState==='consolidating')
            b.setAttribute('aria-pressed',String(checked))
            b.disabled=checked
            states.append(b)
        }
    }
    async function lookup(word,linked=true) {
        const ticket=++lookupId,revision=data.revision
        if(!word.trim())return
        const item=await rpc('lookup',{word,linked,revision})
        if(ticket!==lookupId||revision!==data.revision)return
        current=item
        $('gameWord').hidden=false
        $('gameTerm').textContent=item.term
        renderState(item)
        if(item.sentence&&item.sources.some(s=>s.code==='oald9')){
            item.game=true
            item.automatic=data.auto
            item.suggestion=api('sense',{game:true,word:item.surface,sentence:item.sentence,mode:data.auto?'auto':'cached'})
        }
        renderDictionary($('gameDictionary'),item,api,button)
        document.querySelector('.game-detail').scrollTop=0
        await command('poll')
    }
    $('liveText').onmouseup=e=>{
        const selected=window.getSelection()
        const phrase=selected.rangeCount&&$('liveText').contains(selected.anchorNode)&&$('liveText').contains(selected.focusNode)?selected.toString().trim():''
        const word=phrase||e.target.closest('span')?.textContent
        if(word&&e.button===0)guard(()=>lookup(word))
    }
    $('gameSearch').onsubmit=e=>{
        e.preventDefault()
        guard(()=>lookup(e.currentTarget.querySelector('input').value,false))
    }
    async function ask(question){
        if(!question||pending||!data?.text)return
        if(!data.api)return message('请先在「设置 → 分任务模型」配置 API')
        const history=conversation(),quote=current?.sentence?current.surface:''
        const chat=$('gameAsk'),submit=chat.querySelector('button')
        pending=true
        $('gameChatModel').disabled=true
        submit.textContent='讲解中'
        submit.disabled=true
        try {
            await rpc('ask',{revision:data.revision,question,quote,history:history.slice(-2),chatModel:history.model||''})
            const draft=chat.querySelector('textarea')
            if(draft.value.trim()===question)draft.value=''
            let reply
            do {
                await wait(500)
                reply=await rpc('answer')
            }while(!reply)
            if(reply.error)throw Error(reply.error)
            history.push([question,quote,reply.text])
            if(conversation()===history){
                answers()
                if(document.body.dataset.view==='game')chat.scrollIntoView({block:'nearest'})
            }
        }finally{
            pending=false
            chatModel($('gameChatModel'),data.chatMenu,conversation(),pending)
            submit.textContent='发送'
            submit.disabled=false
        }
    }
    const draft=$('gameAsk').querySelector('textarea')
    draft.onkeydown=e=>{
        if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){
            e.preventDefault()
            guard(()=>ask(draft.value.trim()))
        }
    }
    draft.oninput=()=>{
        if(data?.text&&!data.locked&&!draft.dataset.pinning){
            draft.dataset.pinning='yes'
            guard(async()=>{
                try {await command('pin')}
                finally {delete draft.dataset.pinning}
            })
        }
    }
    on('clearGameChat',()=>{
        if(!data)return
        chats.delete(JSON.stringify([data.signature[0],data.source,data.text]))
        draft.value=''
        answers()
    })
    $('gameAsk').onsubmit=e=>{
        e.preventDefault()
        guard(()=>ask(e.currentTarget.querySelector('textarea').value.trim()))
    }
    for(const prompt of ['讲解本句','分析语法','解释生词','语境释义'])
        $('gamePresets').append(button(prompt,()=>ask(prompt),'quiet-action'))
    document.addEventListener('keydown',event=>{
        const key=event.key.toUpperCase()
        if(!event.ctrlKey||!event.altKey||event.repeat||!data?.blocked.includes(key))return
        const op={L:'study',R:'latest',B:'recent',H:'overlay'}[key]
        if(op) {
            event.preventDefault()
            guard(()=>command(op,{value:!data.overlay}))
        }
    })
    return {
        hasSession:()=>Boolean(data?.running || data?.signature[1]!=null),
        async enter(entryId){
            const panel=$('gamePage')
            panel.inert=true
            try {
                if(entryId)await command('archive',{id:entryId})
                else await command('connect')
            } finally { panel.inert=false }
            if(current){
                const item=current
                item.readState=await api('read_state',{term:item.term})
                if(current===item)renderState(item)
            }
        },
        configure:async tab=>{
            await command('settings',{tab})
        }
    }
}
