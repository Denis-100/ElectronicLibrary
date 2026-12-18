(() => {
    const {$,api,ready,notice,node,status,openLogin,busy} = Library
    const form = $("searchForm"), list = $("books")
    let genres = new Map(), user, timer, controller
    const palettes = [["#31594b","#dce8dc"],["#8b583e","#f0e2d4"],["#46586d","#e3e7ed"],["#725879","#ebe1ed"],["#836138","#efe6cf"],["#506c68","#dce9e5"]]
    function filters() {
        const p = new URLSearchParams()
        for (const [id,key] of Object.entries({search:"query",genreFilter:"genre_id",yearFilter:"publication_year",availabilityFilter:"available",sortBy:"sort_by",sortOrder:"sort_order"})) {
            const value = $(id).value
            if(value) p.set(key,value)
        }
        return p
    }
    function card(book,signal) {
        const el = node("article",undefined,"book-card")
        const art = node("div",undefined,"book-art")
        const colors = palettes[book.genre_id % palettes.length]
        art.style.setProperty("--cover",colors[0]); art.style.setProperty("--cover-bg",colors[1])
        art.setAttribute("aria-hidden","true")
        const cover = node("div",undefined,"book-cover")
        cover.append(node("span",book.author),node("span",book.title))
        art.append(cover)
        const body = node("div",undefined,"book-body")
        body.append(node("h3",book.title,"book-title"),node("p",book.author,"book-author"),node("p",[genres.get(book.genre_id),book.publication_year].filter(Boolean).join(" · "),"book-meta"))
        const actions = node("div",undefined,"book-actions")
        let availability = status("Проверяем наличие")
        actions.append(availability)
        const button = node("button",user ? "Зарезервировать" : "Войти для резерва","button button--primary")
        button.type = "button";button.disabled = true
        if (!user || user.role === "reader") actions.append(button)
        async function refresh() {
            try {
                const data = await api(`/api/books/${book.id}/availability`,{signal})
                if(signal.aborted) return
                const next = status(data.available_count ? `В наличии: ${data.available_count}` : "Нет в наличии",data.available_count ? "good" : "")
                availability.replaceWith(next);availability = next
                button.disabled = !data.available_count
            } catch(error) {
                if(signal.aborted) return
                const next = status("Наличие неизвестно","warn")
                availability.replaceWith(next);availability=next
            }
        }
        button.addEventListener("click", async () => {
            if(!user) {openLogin();return}
            await busy(button,async () => {
                try {
                    await api(`/api/books/${book.id}/reserve`,{method:"POST"})
                    notice($("message"),`Книга «${book.title}» зарезервирована на 48 часов.`)
                    const link=node("a","Открыть мои резервы","button button--text");link.href="/profile"
                    $("message").append(" ",link)
                } catch(error){notice($("message"),error.message,true)}
            })
            // busy() restores enabled state; availability is authoritative.
            await refresh()
        })
        el.append(art,body,actions)
        refresh()
        return el
    }
    async function load() {
        clearTimeout(timer);controller?.abort()
        if(!form.checkValidity()){notice($("message"),"Проверьте год издания.",true);return}
        controller = new AbortController()
        const signal = controller.signal
        notice($("message"),"Загрузка каталога…")
        try{
            const books = await api("/api/books?"+filters(),{signal})
            if(signal.aborted)return
            list.replaceChildren(...books.map(b=>card(b,signal)))
            notice($("message"),`Найдено книг: ${books.length}`)
            if(!books.length) list.append(node("p","Ничего не найдено. Попробуйте изменить фильтры.","empty-panel"))
        }catch(error){if(!signal.aborted){list.replaceChildren();notice($("message"),error.message,true)}}
    }
    function schedule(){clearTimeout(timer);controller?.abort();timer=setTimeout(load,300)}
    form.addEventListener("submit",e=>{e.preventDefault();load()})
    $("search").addEventListener("input",schedule);$("yearFilter").addEventListener("input",schedule)
    for(const id of ["genreFilter","availabilityFilter","sortBy","sortOrder"]) $(id).addEventListener("change",load)
    $("resetFilters").addEventListener("click",()=>{form.reset();load()})
    $("exportAll").addEventListener("click",()=>downloadCsv("/api/books/export",$("exportMessage")))
    $("exportFiltered").addEventListener("click",()=>{if(form.reportValidity())downloadCsv("/api/books/export?"+filters(),$("exportMessage"))})
    ;(async()=>{user=await ready;try{
        const result=await api("/api/books/genres")
        genres=new Map(result.map(g=>[g.id,g.name]))
        for(const g of result){const opt=node("option",g.name);opt.value=g.id;$("genreFilter").append(opt)}
    }catch(error){notice($("message"),error.message,true)}await load()})()
})()
