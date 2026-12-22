window.Shelf = (() => {
    const {node,api,busy,notice,openLogin} = Library
    const base="/api/library/"
    function button(text,run,style="quiet"){
        const b=node("button",text,"button button--"+style)
        b.type="button"
        b.onclick=()=>busy(b,async()=>{
            try{await run()}catch(e){if(dialog.open)notice(message,e.message,true);else alert(e.message)}
        })
        return b
    }
    const dialog=node("dialog",undefined,"dialog shelf"), heading=node("h2"), content=node("div",undefined,"stack")
    const header=node("div",undefined,"dialog-head"),message=node("p","","notice")
    heading.id="shelfTitle"
    dialog.setAttribute("aria-labelledby",heading.id)
    message.setAttribute("role","status")
    const close=button("×",()=>dialog.close(),"quiet")
    close.setAttribute("aria-label","Закрыть")
    header.append(heading,close)
    dialog.append(header,message,content)
    document.body.append(dialog)
    function preview(input,existing=""){
        const image=node("img",undefined,"cover-preview")
        image.alt="Предпросмотр обложки"
        const clear=button("Сбросить выбор",reset,"text")
        const box=node("div",undefined,"preview-box")
        box.append(image,clear)
        input.closest("label")?.after(box)
        if(!box.parentElement)input.after(box)
        function reset(){
            input.value=""
            delete input.dataset.dirty
            image.removeAttribute("src")
            if(existing)image.src=existing
            box.hidden=!existing
            clear.hidden=true
        }
        input.onchange=()=>{
            const file=input.files[0]
            if(!file)return reset()
            if(file.size>5*1024*1024 || !/image\/(jpeg|png|webp)$/.test(file.type)){
                reset()
                return alert("Выберите JPG, PNG или WebP до 5 МБ")
            }
            const reader=new FileReader()
            reader.onload=()=>{
                if(input.files[0]!==file)return
                image.src=reader.result
                box.hidden=clear.hidden=false
            }
            reader.readAsDataURL(file)
        }
        reset()
        return reset
    }
    function bookmark(book,info,reload){
        const mark=button("",async()=>{
            const value=!info.favorite
            await api(base+"favorites/"+book.id+"?value="+value,{method:"PUT"})
            info.favorite=value
            paint()
            await reload()
        })
        mark.classList.add("bookmark")
        mark.innerHTML='<svg viewBox="0 0 24 24" width="23" height="23" aria-hidden="true"><path d="M5 4Q5 2 7 2H17Q19 2 19 4V21L12 16L5 21Z" stroke="currentColor" stroke-linejoin="round" stroke-width="1.8"/></svg>'
        function paint(){
            mark.title=info.favorite?"Убрать из избранного":"Добавить в избранное"
            mark.setAttribute("aria-label",mark.title+" · "+book.title)
            mark.setAttribute("aria-pressed",String(Boolean(info.favorite)))
        }
        paint()
        return mark
    }
    function show(title){
        heading.textContent=title
        content.replaceChildren()
        notice(message)
        if(!dialog.open)dialog.showModal()
        dialog.scrollTop=0
    }
    function row(title,...actions){
        const r=node("div",undefined,"shelf-row")
        r.append(node("span",title),...actions)
        return r
    }
    function pager(target,items,render,size=24){
        let page=0
        function draw(){
            render(items.slice(page*size,(page+1)*size))
            target.replaceChildren()
            if(items.length<=size)return
            const move=n=>{page+=n;draw();target.scrollIntoView({block:"start"})}
            const prev=button("Назад",()=>move(-1)), next=button("Далее",()=>move(1))
            prev.disabled=!page
            next.disabled=(page+1)*size>=items.length
            target.append(prev,node("span",String(page+1)+" / "+Math.ceil(items.length/size)),next)
        }
        draw()
    }
    async function details(book,info,user,reload){
        const reviews=await api(base+"reviews/"+book.id)
        show(book.title)
        const file=base+"files/"+book.id+"/"
        const meta=node("div",undefined,"shelf-info")
        if(info.cover){
            const image=node("img");image.src=file+"cover";image.alt="Обложка"
            meta.append(image)
        }
        const byline=node("div",undefined,"book-byline")
        meta.append(byline)
        byline.append(node("strong",[book.author,book.publication_year].filter(Boolean).join(" · ")))
        content.append(meta,node("p",book.description||"Описание пока не добавлено.","shelf-text"))
        if(info.pdf){
            if(user){
                const link=node("a","Читать PDF","button button--primary")
                link.href=file+"pdf";link.target="_blank";link.rel="noopener"
                content.append(link)
            }else content.append(button("Войти для чтения",()=>{dialog.close();openLogin()}))
        }
        if(user?.role==="reader"){
            byline.append(bookmark(book,info,reload))
            const own=reviews.find(r=>r.user_id===user.id)
            const stars=node("select"),text=node("textarea")
            stars.setAttribute("aria-label","Моя оценка")
            for(let n=5;n>=1;n--)stars.add(new Option("★".repeat(n)+" · "+n,n))
            stars.value=own?.rating||5
            text.maxLength=1500;text.placeholder="Ваш отзыв (необязательно)";text.value=own?.review||""
            const save=async body=>{
                await api(base+"reviews/"+book.id,{method:"PUT",body})
                await reload()
                await details(book,info,user,reload)
            }
            content.append(node("h3","Моя оценка"),stars,text,
                button("Сохранить оценку",()=>save({rating:Number(stars.value),review:text.value}),"primary"))
            if(own)content.append(button("Удалить мою оценку и отзыв",()=>confirm("Удалить отзыв и оценку?")&&save({}),"danger"))
        }
        content.append(node("h3","Отзывы и оценки · "+reviews.length))
        for(const r of reviews)content.append(row(r.author+" · "+"★".repeat(r.rating)),node("p",r.review,"shelf-text"))
    }
    async function manage(book,reload){
        const file=base+"files/"+book.id+"/"
        const [copies,summary]=await Promise.all([api(base+"inventory/"+book.id),api(base+"summary")])
        const info=summary.find(i=>i.id===book.id)
        if(!info)throw Error("Обновите фонд")
        show(book.title)
        const text=node("textarea")
        text.maxLength=4000;text.value=book.description||"";text.placeholder="О чём эта книга?"
        content.append(node("h3","Описание"),text,button("Сохранить описание",async()=>{
            await api(base+"description/"+book.id,{method:"PUT",body:{text:text.value}})
            book.description=text.value;delete text.dataset.dirty;notice(message,"Описание сохранено");await reload()
        }))
        function protectFile(other){
            if([...content.querySelectorAll('input[type="file"]')].some(i=>i!==other && i.files.length))
                throw Error("Сначала загрузите выбранный файл или сбросьте выбор")
        }
        for(const kind of ["cover","pdf"]){
            const input=node("input")
            input.type="file";input.accept=kind==="pdf"?".pdf":".jpg,.jpeg,.png,.webp"
            const name=kind==="pdf"?"PDF · до 25 МБ":"Обложка · до 5 МБ"
            input.setAttribute("aria-label",name)
            const group=node("div",undefined,"actions")
            const change=async remove=>{
                if(text.value!==(book.description||""))throw Error("Сначала сохраните описание")
                protectFile(input)
                if(!remove&&!input.files[0])throw Error("Сначала выберите файл")
                if(info[kind]&&!confirm(remove?"Удалить файл?":"Заменить текущий файл?"))return
                const res=await fetch(file+kind,remove?{method:"DELETE"}:{method:"PUT",body:input.files[0]})
                if(!res.ok)throw Error((await res.json()).detail)
                await reload();await manage(book,reload);notice(message,remove?"Файл удалён":"Файл сохранён")
            }
            group.append(button(info[kind]?"Заменить":"Загрузить",()=>change(false)))
            if(info[kind]){
                const a=node("a","Открыть","button button--text")
                a.href=file+kind;a.target="_blank";a.rel="noopener"
                group.append(a,button("Удалить",()=>change(true),"danger"))
            }
            content.append(node("h3",name),input,group)
            if(kind==="cover")preview(input,info.cover?file+"cover":"")
            else {
                const reset=button("Сбросить выбор",()=>{
                    input.value=""
                    delete input.dataset.dirty
                    reset.hidden=true
                },"text")
                reset.hidden=true
                input.onchange=()=>{reset.hidden=!input.files.length}
                group.append(reset)
            }
        }
        content.append(node("h3","Инвентарь · "+copies.length))
        for(const c of copies){
            const label=c.due_date?"Выдан до "+c.due_date:c.expires_at?"Резерв до "+new Date(c.expires_at).toLocaleString("ru-RU"):c.is_active?"Свободен":"Списан"
            const line=row([c.inventory_number,label,c.full_name].filter(Boolean).join(" · "))
            if(!c.due_date&&!c.expires_at){
                const action=c.is_active?"Списать":"Восстановить"
                line.append(button(action,async()=>{
                    if(text.value!==(book.description||""))throw Error("Сначала сохраните описание")
                    protectFile()
                    if(!confirm(action+" "+c.inventory_number+"?"))return
                    await api(base+"inventory/"+book.id+"/"+c.id+"?value="+!c.is_active,{method:"PUT"})
                    await reload();await manage(book,reload)
                }))
            }
            content.append(line)
        }
    }
    async function archive(reload){
        const books=await api(base+"archive")
        show("Архив книг")
        if(!books.length)content.append(node("p","Архив пуст"))
        for(const b of books)content.append(row(b.title+" · "+b.author,button("Восстановить",async()=>{
            if(!confirm("Вернуть «"+b.title+"» в фонд?"))return
            await api(base+"restore/"+b.id,{method:"POST"})
            await reload();await archive(reload)
        })))
    }
    async function genres(){
        const list=await api("/api/books/genres")
        show("Жанры")
        for(const g of [{id:0,name:""},...list]){
            const input=node("input")
            input.value=g.name;input.placeholder="Новый жанр";input.maxLength=100
            input.setAttribute("aria-label",g.name||input.placeholder)
            const change=async remove=>{
                if(remove&&!confirm("Удалить жанр «"+g.name+"»?"))return
                await api(base+"genres/"+g.id,remove?{method:"DELETE"}:{method:"PUT",body:{name:input.value}})
                location.reload()
            }
            const line=node("div",undefined,"shelf-row")
            line.classList.add("genre-line")
            const save=button(g.id?"✓":"＋",()=>change(false))
            save.title=g.id?"Сохранить жанр":"Добавить жанр"
            save.setAttribute("aria-label",save.title)
            line.append(input,save)
            if(g.id){
                const remove=button("×",()=>change(true),"danger")
                remove.title="Удалить жанр "+g.name
                remove.setAttribute("aria-label",remove.title)
                line.append(remove)
            }
            content.append(line)
        }
    }
    function reservations(copies,readers,pick){
        show("Активные резервы")
        const list=copies.filter(c=>c.reserved_for)
        if(!list.length)content.append(node("p","Сейчас резервов нет"))
        for(const c of list){
            const reader=readers.find(r=>r.id===c.reserved_for)
            content.append(row([c.title,c.inventory_number,reader?.full_name,new Date(c.expires_at).toLocaleString("ru-RU")].join(" · "),
                button("К выдаче",()=>{dialog.close();pick(c)})))
        }
    }
    return {preview,bookmark,button,pager,details,manage,archive,genres,reservations}
})()
