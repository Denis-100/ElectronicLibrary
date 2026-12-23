(() => {
    const {$,api,ready,notice,node,status,openLogin,busy} = Library
    const form = $("searchForm"), list = $("books")
    let genres = new Map(), user, timer, controller
    const compactLayout = window.matchMedia("(max-width: 740px)")
    const updateFilterDisclosure = () => { $("catalogAdvanced").open = !compactLayout.matches }
    updateFilterDisclosure()
    compactLayout.addEventListener("change",updateFilterDisclosure)
    function showActiveFilters() {
        const count = ["genreFilter","yearFilter","availabilityFilter"].filter(id=>$(id).value).length
            + Number($("sortBy").value!=="title" || $("sortOrder").value!=="asc")
        const hint = $("activeCatalogFilters")
        hint.textContent = `Выбрано: ${count}`
        hint.hidden = count===0
    }
    const palettes = [["#31594b","#dce8dc"],["#8b583e","#f0e2d4"],["#46586d","#e3e7ed"],["#725879","#ebe1ed"],["#836138","#efe6cf"],["#506c68","#dce9e5"]]
    function filters() {
        const p = new URLSearchParams()
        for (const [id,key] of Object.entries({search:"query",genreFilter:"genre_id",yearFilter:"publication_year",availabilityFilter:"available",sortBy:"sort_by",sortOrder:"sort_order"})) {
            const value = $(id).value
            if(value) p.set(key,value)
        }
        if(pdfOnly)p.set("pdf_only","true")
        return p
    }
    const tools=node("div",undefined,"shelf-tools"),pages=node("div",undefined,"shelf-tools")
    list.before(tools,pages)
    let favorites=false, pdfOnly=false
    function card(book,signal,info) {
        const card = node("article",undefined,"book-card")
        const art = node("div",undefined,"book-card__art")
        const [color,background] = palettes[book.genre_id % palettes.length] ?? palettes[0]
        art.style.setProperty("--cover",color)
        art.style.setProperty("--cover-bg",background)
        art.setAttribute("aria-hidden","true")
        const cover = node("div",undefined,"book-card__cover")
        cover.append(node("span",book.author,"book-card__cover-author"),node("span",book.title,"book-card__cover-title"))
        if(info.cover){
            const image=node("img",undefined,"book-card__cover photo")
            image.alt="";image.src="/api/library/files/"+book.id+"/cover";image.loading="lazy"
            art.append(image)
        }else art.append(cover)

        const title = node("h3",book.title,"book-card__title")
        title.id = `book-title-${book.id}`
        card.setAttribute("aria-labelledby",title.id)
        const body = node("div",undefined,"book-card__body")
        body.append(node("p",[genres.get(book.genre_id),book.publication_year].filter(Boolean).join(" · "),"book-card__meta"),
                    title,node("p",book.author,"book-card__author"))

        if(user?.role==="reader")card.append(Shelf.bookmark(book,info,load))
        body.append(node("small",[info.score?"★ "+info.score+" ("+info.votes+")":"",info.pdf?"PDF":""].filter(Boolean).join(" · "),"muted"),
            Shelf.button("Подробнее и отзывы",()=>Shelf.details(book,info,user,load,genres.get(book.genre_id)),"text"))
        const actions = node("footer",undefined,"book-card__actions")
        const canReserve = !user || user.role === "reader"
        actions.classList.toggle("book-card__actions--readonly",!canReserve)
        let availability = status("Проверяем наличие")
        availability.id = `book-availability-${book.id}`
        actions.append(availability)
        const button = node("button","Проверяем наличие","button button--primary")
        button.type = "button"
        button.disabled = true
        button.setAttribute("aria-describedby",availability.id)
        let readInstead=false
        if (canReserve || info.pdf && !info.available_count) actions.append(button)

        function showAvailability(label,tone,actionLabel,enabled = false) {
            const next = status(label,tone)
            next.id = availability.id
            availability.replaceWith(next)
            availability = next
            button.textContent = actionLabel
            button.disabled = !enabled
        }
        async function refresh(initial) {
            button.disabled = true
            try {
                const data = initial || await api(`/api/books/${book.id}/availability`,{signal})
                if(signal.aborted) return
                const count = data?.available_count
                if (!Number.isSafeInteger(count) || count < 0) throw new Error("Наличие не подтверждено")
                readInstead=count===0 && info.pdf
                if(readInstead) showAvailability("Электронная книга","good",user?"Читать PDF":"Войти для чтения",true)
                else if (count === 0) showAvailability("Нет в наличии","unavailable","Резерв недоступен")
                else showAvailability(`В наличии: ${count}`,"good",user ? "Зарезервировать" : "Войти для резерва",true)
            } catch(error) {
                if(!signal.aborted) showAvailability("Наличие неизвестно","warn","Резерв недоступен")
            }
        }
        button.addEventListener("click", async () => {
            if (button.disabled || signal.aborted) return
            if (!user) {openLogin();return}
            if (readInstead) {
                window.open("/api/library/files/"+book.id+"/pdf","_blank","noopener")
                return
            }
            await busy(button,async () => {
                try {
                    await api(`/api/books/${book.id}/reserve`,{method:"POST"})
                    window.dispatchEvent(new Event("library:notification"))
                    notice($("message"),`Книга «${book.title}» зарезервирована на 48 часов.`)
                    const link = node("a","Открыть мои резервы","button button--text")
                    link.href = "/profile"
                    $("message").append(" ",link)
                } catch(error) {notice($("message"),error.message,true)}
            })
            // После каждой попытки заново сверяем остаток, не меняем его в браузере.
            await refresh()
        })
        card.append(art,body,actions)
        refresh(info)
        return card
    }
    async function load() {
        showActiveFilters()
        clearTimeout(timer);controller?.abort()
        if(!form.checkValidity()){notice($("message"),"Проверьте год издания.",true);return}
        controller = new AbortController()
        const signal = controller.signal
        notice($("message"),"Загрузка каталога…")
        try{
            const [all,stats]=await Promise.all([api("/api/books?"+filters(),{signal}),api("/api/library/summary",{signal})])
            const index=new Map(stats.map(i=>[i.id,i]))
            const books=all.filter(b=>index.has(b.id)&&(!favorites||index.get(b.id).favorite))
            if(signal.aborted)return
            Shelf.pager(pages,books,part=>list.replaceChildren(...part.map(b=>card(b,signal,index.get(b.id)))))
            notice($("message"),`Найдено книг: ${books.length}`)
            if(!books.length) list.append(node("p",favorites&&!stats.some(i=>i.favorite)?"Здесь появятся книги, которые вы отметите закладкой в каталоге.":"Ничего не найдено. Попробуйте изменить фильтры или очистить поиск.","empty-panel book-grid__empty"))
        }catch(error){if(!signal.aborted){list.replaceChildren();notice($("message"),error.message,true)}}
    }
    function schedule(){clearTimeout(timer);controller?.abort();timer=setTimeout(load,300)}
    form.addEventListener("submit",e=>{e.preventDefault();load()})
    $("search").addEventListener("input",schedule);$("yearFilter").addEventListener("input",schedule)
    for(const id of ["genreFilter","availabilityFilter","sortBy","sortOrder"]) $(id).addEventListener("change",load)
    const pdfToggle=Shelf.button("С PDF",()=>{
        setPdfFilter(!pdfOnly)
        return load()
    })
    function setPdfFilter(value){
        pdfOnly=value
        pdfToggle.setAttribute("aria-pressed",String(value))
        pdfToggle.className="button button--"+(value?"primary":"quiet")
        pdfToggle.textContent=value?"✓ С PDF":"С PDF"
    }
    setPdfFilter(false)
    tools.append(pdfToggle)
    $("resetFilters").addEventListener("click",()=>{form.reset();setPdfFilter(false);load()})
    $("exportAll").addEventListener("click",()=>downloadCsv("/api/books/export",$("exportMessage")))
    $("exportFiltered").addEventListener("click",()=>{if(form.reportValidity())downloadCsv("/api/books/export?"+filters()+(favorites?"&favorites=true":""),$("exportMessage"))})
    ;(async()=>{user=await ready
        if(user?.role==="reader"){
            favorites=new URLSearchParams(location.search).get("favorites")==="1"
            if(favorites)$("catalog-title").textContent="Избранное"
        }
        tools.append(Shelf.button("Обновить",load,"text"))
        try{
        const result=await api("/api/books/genres")
        genres=new Map(result.map(g=>[g.id,g.name]))
        for(const g of result){const opt=node("option",g.name);opt.value=g.id;$("genreFilter").append(opt)}
    }catch(error){notice($("message"),error.message,true)}await load()})()
})()
