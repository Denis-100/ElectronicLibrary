/* Личный центр уведомлений. Данные и права определяет сервер. */
;(() => {
    const {$,api,ready,notice,node,status} = Library
    const endpoint = "/api/me/notifications"
    const names = Object.freeze({
        reservation_created: "Книга зарезервирована",
        due_soon:"Срок возврата сегодня или завтра", overdue:"Срок возврата истёк", renewed:"Выдача продлена на 14 дней",
        loan_issued: "Книга выдана",
        loan_returned: "Книга возвращена",
    })
    const dateFormat = new Intl.DateTimeFormat("ru-RU",{
        timeZone:"Europe/Moscow",dateStyle:"medium",timeStyle:"short",
    })
    const identity = $("accountStatus")
    const logout = $("signOut")
    const trigger = makeButton("", "button button--quiet notifications__trigger", "notifications-trigger")
    const svgNS = "http://www.w3.org/2000/svg"
    const icon = document.createElementNS(svgNS,"svg")
    icon.setAttribute("class","notifications__icon")
    icon.setAttribute("viewBox","0 0 24 24")
    icon.setAttribute("focusable","false")
    const bell = document.createElementNS(svgNS,"path")
    bell.setAttribute("d","M18 9a6 6 0 0 0-12 0c0 3-1 5-2 6v1h16v-1c-1-1-2-3-2-6M10 19a2 2 0 0 0 4 0")
    icon.append(bell)
    const badge = node("span","","notifications__badge")
    badge.id = "notifications-badge"
    badge.hidden = true
    icon.setAttribute("aria-hidden","true")
    badge.setAttribute("aria-hidden","true")
    trigger.append(icon,badge)
    trigger.hidden = true
    trigger.setAttribute("aria-label","Уведомления")
    trigger.setAttribute("aria-haspopup","dialog")
    trigger.setAttribute("aria-controls","notifications-dialog")

    const dialog = node("dialog",undefined,"dialog notifications")
    dialog.id = "notifications-dialog"
    dialog.setAttribute("aria-labelledby","notifications-title")
    const head = node("div",undefined,"dialog-head")
    const title = node("h2","Уведомления")
    title.id = "notifications-title"
    const close = makeButton("×","button button--quiet")
    close.setAttribute("aria-label","Закрыть уведомления")
    head.append(title,close)
    const commands = node("div",undefined,"notifications__commands")
    const countLabel = node("p","","muted")
    const markAll = makeButton("Отметить все прочитанными","button button--quiet","notifications-read-all")
    markAll.disabled = true
    commands.append(countLabel,markAll)
    const message = node("p","","notice")
    message.setAttribute("role","status")
    const list = node("ul",undefined,"notifications__list")
    list.id = "notifications-list"
    const more = makeButton("Показать ещё","button button--quiet","notifications-more")
    more.hidden = true
    dialog.append(head,commands,message,list,more)

    let serial = 0, cursor = null, loading = false, writing = false, unread = 0
    let summaryLoading = false, summaryQueued = false
    const displayed = new Map()
    const active = () => !identity.hidden && !trigger.hidden

    function makeButton(text,css,id) {
        const button = node("button",text,css)
        button.type = "button"
        if (id) button.id = id
        return button
    }
    function updateControls() {
        markAll.disabled = unread===0 || loading || writing
        more.disabled = loading || writing
        for (const item of displayed.values()) item.read.disabled = loading || writing
    }
    function showCount(count) {
        unread = count
        badge.hidden = count===0
        badge.textContent = count>99 ? "99+" : String(count)
        trigger.setAttribute("aria-label",count ? `Уведомления, непрочитанных: ${count}` : "Уведомления")
        countLabel.textContent = `Непрочитанных: ${count}`
        updateControls()
    }
    function stopIfSignedOut(error) {
        if (error.status!==401 && error.status!==403) return false
        ++serial
        trigger.hidden = true
        if (dialog.open) dialog.close()
        list.replaceChildren()
        displayed.clear()
        showCount(0)
        return true
    }
    function rowFor(item) {
        const row = node("li",undefined,"notifications__item")
        const copy = node("div",undefined,"notifications__body")
        const timestamp = node("time",dateFormat.format(new Date(item.created_at)),"muted")
        timestamp.dateTime = item.created_at
        copy.append(node("strong",names[item.kind]),node("p",item.book_title),timestamp)
        const footer = node("div",undefined,"notifications__state")
        const tag = status("Прочитано")
        const read = makeButton("Отметить прочитанным","button button--text")
        read.setAttribute("aria-label",`Отметить прочитанным: ${item.book_title}`)
        footer.append(tag,read)
        row.append(copy,footer)
        const update = readAt => {
            const readItem = Boolean(readAt)
            tag.hidden = !readItem
            read.hidden = readItem
            row.classList.toggle("notifications__item--unread",!readItem)
            if (!readItem) read.disabled = writing
        }
        update(item.read_at)
        read.addEventListener("click",()=>mark(`${endpoint}/${item.id}/read`,item.id))
        displayed.set(item.id,{update,read})
        return row
    }
    async function load({append=false}={}) {
        if (!active() || loading || writing || (append && cursor===null)) return
        const turn = ++serial
        loading = true
        updateControls()
        notice(message, "Загрузка уведомлений…")
        try {
            const query = append ? `?before_id=${cursor}` : ""
            const data = await api(endpoint+query)
            if (!active() || turn!==serial) return
            if (!append) {list.replaceChildren();displayed.clear()}
            list.append(...data.items.map(rowFor))
            cursor = data.next_before_id
            more.hidden = cursor===null
            showCount(data.unread_count)
            notice(message,displayed.size ? "" : "Пока нет уведомлений. Здесь появятся ваши резервы, выдачи и возвраты.")
        } catch(error) {
            if (turn===serial && !stopIfSignedOut(error)) notice(message,error.message,true)
        } finally {
            loading = false
            updateControls()
        }
    }
    async function mark(url,id=null) {
        if (!active() || writing || loading) return
        writing = true
        updateControls()
        try {
            const previousFocus = document.activeElement
            const data = await api(url,{method:"PATCH"})
            if (!active()) return
            if (id===null) for (const item of displayed.values()) item.update(true)
            else displayed.get(id)?.update(true)
            notice(message,id===null ? "Все уведомления отмечены прочитанными." : "Уведомление отмечено прочитанным.")
            writing = false
            showCount(data.unread_count)
            // A confirmed read action hides its own button. Focus the next
            // control so that a keyboard user stays in the dialog.
            if (previousFocus.hidden || previousFocus.disabled) close.focus()
        } catch(error) {
            if (!stopIfSignedOut(error)) notice(message,error.message,true)
        } finally {
            writing = false
            updateControls()
        }
    }
    async function refreshBadge() {
        if (!active() || document.hidden || dialog.open || writing) return
        if (summaryLoading) {summaryQueued = true;return}
        const turn = serial
        summaryLoading = true
        try {
            const data = await api(endpoint+"?limit=1")
            if (turn===serial && active() && !dialog.open) showCount(data.unread_count)
        } catch(error) {
            if (turn===serial) stopIfSignedOut(error)
        } finally {
            summaryLoading = false
            if (summaryQueued) {summaryQueued = false;refreshBadge()}
        }
    }

    trigger.addEventListener("click",()=>{
        if (!active() || dialog.open) return
        dialog.showModal()
        load()
    })
    close.addEventListener("click",()=>dialog.close())
    markAll.addEventListener("click",()=>mark(endpoint+"/read-all"))
    more.addEventListener("click",()=>load({append:true}))

    ready.then(user=>{
        if (!user || identity.hidden) return
        logout.before(trigger)
        document.body.append(dialog)
        trigger.hidden = false
        refreshBadge()
        const timer = setInterval(refreshBadge,30_000)
        document.addEventListener("visibilitychange",refreshBadge)
        window.addEventListener("focus",refreshBadge)
        window.addEventListener("library:notification",refreshBadge)
        const accountObserver = new MutationObserver(()=>{
            if (!identity.hidden) return
            ++serial
            clearInterval(timer)
            document.removeEventListener("visibilitychange",refreshBadge)
            window.removeEventListener("focus",refreshBadge)
            window.removeEventListener("library:notification",refreshBadge)
            trigger.hidden = true
            if (dialog.open) dialog.close()
            list.replaceChildren()
            displayed.clear()
            accountObserver.disconnect()
        })
        accountObserver.observe(identity,{attributes:true,attributeFilter:["hidden"]})
    })
})()
