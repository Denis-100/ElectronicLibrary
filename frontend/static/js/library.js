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
    header.append(heading,button("Закрыть",()=>dialog.close(),"text"))
    dialog.append(header,message,content)
    document.body.append(dialog)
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
        meta.append(node("strong",[book.author,book.publication_year].filter(Boolean).join(" · ")))
        content.append(meta,node("p",book.description||"Описание пока не добавлено.","shelf-text"))
        if(info.pdf){
            if(user){
                const link=node("a","Читать PDF","button button--primary")
                link.href=file+"pdf";link.target="_blank";link.rel="noopener"
                content.append(link)
            }else content.append(button("Войти для чтения",()=>{dialog.close();openLogin()}))
        }
        if(user?.role==="reader"){
            content.append(button(info.favorite?"Убрать из избранного":"Добавить в избранное",async()=>{
                await api(base+"favorites/"+book.id+"?value="+!info.favorite,{method:"PUT"})
                dialog.close();await reload()
            }))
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
            book.description=text.value;notice(message,"Описание сохранено");await reload()
        }))
        for(const kind of ["cover","pdf"]){
            const input=node("input")
            input.type="file";input.accept=kind==="pdf"?".pdf":".jpg,.jpeg,.png,.webp"
            const name=kind==="pdf"?"PDF · до 25 МБ":"Обложка · до 5 МБ"
            input.setAttribute("aria-label",name)
            const group=node("div",undefined,"actions")
            const change=async remove=>{
                if(text.value!==(book.description||""))throw Error("Сначала сохраните описание")
                if(!remove&&!input.files[0])throw Error("Сначала выберите файл")
                if(info[kind]&&!confirm(remove?"Удалить файл?":"Заменить текущий файл?"))return
                const res=await fetch(file+kind,remove?{method:"DELETE"}:{method:"PUT",body:input.files[0]})
                if(!res.ok)throw Error((await res.json()).detail)
                await manage(book,reload);notice(message,remove?"Файл удалён":"Файл сохранён")
            }
            group.append(button(info[kind]?"Заменить":"Загрузить",()=>change(false)))
            if(info[kind]){
                const a=node("a","Открыть","button button--text")
                a.href=file+kind;a.target="_blank";a.rel="noopener"
                group.append(a,button("Удалить",()=>change(true),"danger"))
            }
            content.append(node("h3",name),input,group)
        }
        content.append(node("h3","Инвентарь · "+copies.length))
        for(const c of copies){
            const label=c.due_date?"Выдан до "+c.due_date:c.expires_at?"Резерв до "+new Date(c.expires_at).toLocaleString("ru-RU"):c.is_active?"Свободен":"Списан"
            const line=row([c.inventory_number,label,c.full_name].filter(Boolean).join(" · "))
            if(!c.due_date&&!c.expires_at){
                const action=c.is_active?"Списать":"Восстановить"
                line.append(button(action,async()=>{
                    if(text.value!==(book.description||""))throw Error("Сначала сохраните описание")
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
            line.append(input,button(g.id?"Сохранить":"Добавить",()=>change(false)))
            if(g.id)line.append(button("Удалить",()=>change(true),"danger"))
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
    return {button,pager,details,manage,archive,genres,reservations}
})()
