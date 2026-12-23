// Only model IDs leave this control. The backend chooses the API endpoint and key.
export function chatModel(select, menu, chat, pending) {
    select.parentElement.hidden = !menu
    if (!menu) return
    const choices = Object.entries(menu.choices)
    const current = menu.default
    select.replaceChildren(new Option('默认 · ' + menu.choices[current], ''))
    for (const [id, name] of choices) {
        if (id !== current) select.add(new Option(name, id))
    }
    select.value = chat.model || ''
    if (select.selectedIndex < 0) select.value = chat.model = ''
    select.disabled = pending || choices.length < 2
    select.onchange = () => { chat.model = select.value }
}
