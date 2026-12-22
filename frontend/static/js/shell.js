/* Общая навигация, сессия и безопасный вывод текста. */
window.Library = (() => {
    const $ = id => document.getElementById(id)
    const roleNames = {reader: "Читатель", librarian: "Библиотекарь", admin: "Администратор"}
    const initials = name => name.trim().split(/\s+/).slice(0, 2).map(s => s[0]).join("").toUpperCase()
    const notice = (element, text = "", error = false) => {
        element.textContent = text
        element.dataset.error = String(error)
    }
    const node = (tag, text, cls) => {
        const element = document.createElement(tag)
        if (text !== undefined) element.textContent = text
        if (cls) element.className = cls
        return element
    }
    const status = (text, kind = "") => node("span", text, "status" + (kind ? " status--" + kind : ""))
    async function api(url, options = {}) {
        const {body, ...rest} = options
        const response = await fetch(url, {
            cache: "no-store", ...rest,
            ...(body === undefined ? {} : body instanceof FormData ? {body} : {headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)})
        })
        let data
        try { data = await response.json() } catch { data = null }
        if (!response.ok) {
            const error = new Error(typeof data?.detail === "string" ? data.detail : "Не удалось выполнить запрос")
            error.status = response.status
            throw error
        }
        return data
    }
    const dialog = $("authDialog"), form = $("authForm")
    let registering = false
    const resetAuth = mode => {
        registering = mode
        $("authTitle").textContent = mode ? "Создать аккаунт" : "Вход в библиотеку"
        $("authHint").textContent = mode ? "Регистрация нового читателя." : "Войдите, чтобы резервировать книги и открыть личный кабинет."
        $("authSubmit").textContent = mode ? "Зарегистрироваться" : "Войти"
        $("authToggle").textContent = mode ? "Уже есть аккаунт? Войти" : "Создать аккаунт"
        $("authNameField").hidden = !mode
        form.elements.full_name.required = mode
        form.elements.password.autocomplete = mode ? "new-password" : "current-password"
        form.elements.password.minLength = mode ? 8 : 0
        form.elements.password.maxLength = 128
        notice($("authMessage"))
    }
    function openLogin() {
        form.reset()
        resetAuth(false)
        if (!dialog.open) dialog.showModal()
    }
    $("signIn").addEventListener("click", openLogin)
    document.querySelectorAll("[data-login]").forEach(b => b.addEventListener("click", openLogin))
    $("closeAuth").addEventListener("click", () => dialog.close())
    $("authToggle").addEventListener("click", () => resetAuth(!registering))
    dialog.addEventListener("close", () => form.reset())
    form.addEventListener("submit", async event => {
        event.preventDefault()
        const data = Object.fromEntries(new FormData(form))
        const submit = $("authSubmit")
        submit.disabled = true
        notice($("authMessage"))
        try {
            if (registering) {
                await api("/api/auth/register", {method:"POST",body:data})
                resetAuth(false)
                form.elements.password.value = ""
                notice($("authMessage"), "Аккаунт создан. Теперь войдите.")
            } else {
                await api("/api/auth/login", {method:"POST",body:{email:data.email,password:data.password}})
                location.reload()
            }
        } catch (error) { notice($("authMessage"),error.message,true) }
        finally { submit.disabled = false }
    })
    async function logout() {
        $("signOut").disabled = true
        try { await api("/api/auth/logout", {method:"POST"}); location.assign("/") }
        catch (error) { notice($("shellMessage"),error.message,true); $("signOut").disabled = false }
    }
    $("signOut").addEventListener("click", logout)
    const ready = (async () => {
        try {
            const user = await api("/api/auth/me")
            $("accountName").textContent = user.full_name
            $("accountRole").textContent = roleNames[user.role]
            $("accountAvatar").textContent = initials(user.full_name)
            $("accountStatus").hidden = false
            $("signOut").hidden = false
            $("signIn").hidden = true
            document.querySelectorAll("[data-member]").forEach(el => {el.hidden = false})
            document.querySelectorAll("[data-staff]").forEach(el => {el.hidden = !["librarian","admin"].includes(user.role)})
            document.querySelectorAll("[data-admin]").forEach(el => {el.hidden = user.role !== "admin"})
            if(user.role==="reader"){
                const catalog=document.querySelector('.nav a[href="/"]')
                const link=node("a",undefined,"nav-link")
                link.href="/?favorites=1"
                link.append(node("span","☆","nav-icon"),"Избранное")
                catalog.after(link)
                if(location.pathname==="/" && new URLSearchParams(location.search).get("favorites")==="1"){
                    catalog.removeAttribute("aria-current")
                    link.setAttribute("aria-current","page")
                }
            }
            return user
        } catch(error) {
            if(error.status !== 401) notice($("shellMessage"), "Не удалось проверить вход: " + error.message, true)
            return null
        }
    })()
    function deny(element, user) {
        notice(element, user ? "У вашей роли нет доступа к этому разделу." : "Войдите в аккаунт, чтобы открыть этот раздел.", true)
        if (!user) {
            const button = node("button","Войти","button button--primary")
            button.type = "button"
            button.addEventListener("click",openLogin)
            element.append(" ",button)
        }
    }
    async function busy(button, action) {
        button.disabled = true
        try {return await action()} finally {button.disabled = false}
    }
    return {$, api, ready, notice, node, status, roleNames, initials, openLogin, deny, busy}
})()

// Keep additions common to all screens and inherit the deployed asset version.
;(() => {
    const source = new URL(document.currentScript.src)
    const stylesheet = document.createElement("link")
    stylesheet.rel = "stylesheet"
    const css = new URL("../css/notifications.css",source)
    css.search = source.search
    stylesheet.href = css
    const script = document.createElement("script")
    const js = new URL("./notifications.js",source)
    js.search = source.search
    script.src = js
    document.head.append(stylesheet,script)
})()

// Route backdrop clicks and Escape through the same controls as the close button.
;(()=>{
    const outside=(d,e)=>{
        const r=d.getBoundingClientRect()
        return e.target===d && (e.clientX<r.left || e.clientX>r.right || e.clientY<r.top || e.clientY>r.bottom)
    }
    let started
    document.addEventListener("pointerdown",e=>{
        started=e.target instanceof HTMLDialogElement && outside(e.target,e)?e.target:null
    },true)
    document.addEventListener("input",e=>{
        if(e.target.closest("#bookDialog,#copiesDialog,.shelf"))e.target.dataset.dirty="true"
    })
    document.addEventListener("close",e=>{
        if(e.target instanceof HTMLDialogElement)
            e.target.querySelectorAll("[data-dirty]").forEach(el=>delete el.dataset.dirty)
    },true)
    document.addEventListener("cancel",e=>{
        if(e.target instanceof HTMLDialogElement){
            e.preventDefault()
            e.target.querySelector(".dialog-head button")?.click()
        }
    },true)
    document.addEventListener("click",e=>{
        const d=e.target.closest("dialog")
        if(!d)return
        if(started===d && outside(d,e)){
            started=null
            d.querySelector(".dialog-head button")?.click()
        }else if(e.target.closest(".dialog-head button") &&
            (d.querySelector('button[type="submit"]:disabled') && d.id==="bookDialog" ||
             (d.querySelector("[data-dirty]") && !confirm("Закрыть без сохранения изменений?")))){
            e.preventDefault()
            e.stopImmediatePropagation()
        }
    },true)
})()
