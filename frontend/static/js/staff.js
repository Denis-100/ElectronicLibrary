(() => {
    const {$,api,ready,notice,node,status,deny,busy}=Library
    const form=$("bookForm"),dialog=$("bookDialog")
    let editingId=null,books=[],copies=[],readers=[],copyBookId=null,counts=new Map()
    const copiesDialog=$("copiesDialog"),copiesForm=$("copiesForm")
    const limit=100, selection=new Set()
    const bulkDialog=$("bookBulkDialog"), bulkForm=$("bookBulkForm"), bulkGenre=$("bookBulkGenre")
    let visibleBooks=[], bulkSnapshot=[], bulkAction=null, bulkPending=false
    const bulkHint="Можно выбрать до 100 книг из показанных."

    const staffPanel=$("staffPanel")
    const sectionButtons=Array.from(staffPanel.querySelectorAll("[data-mobile-section-choice]"))
    for(const button of sectionButtons){
        button.addEventListener("click",()=>{
            const section=button.dataset.mobileSectionChoice
            if(section===staffPanel.dataset.mobileSection)return
            staffPanel.dataset.mobileSection=section
            for(const candidate of sectionButtons){
                candidate.setAttribute("aria-pressed",String(candidate===button))
            }
            // Leave focus on the control; return from a long scrolled list
            // to the start of the selected section rather than its old offset.
            if(staffPanel.getBoundingClientRect().top<0)staffPanel.scrollIntoView({block:"start",behavior:"instant"})
        })
    }


    function renderSelection(note=bulkHint){
        $("bulkCount").textContent="Выбрано: "+selection.size
        for(const action of [$("openBulkGenre"),$("openBulkArchive"),bulkRestore])action.disabled=!selection.size
        $("bulkClear").disabled=!selection.size
        const large=visibleBooks.length>limit
        $("bulkSelectVisible").disabled=large||!visibleBooks.length||selection.size===visibleBooks.length
        $("bulkSelectionNote").textContent=large?note+" Чтобы выбрать все показанные, уточните поиск.":note
        for(const box of $("staffBooks").querySelectorAll("[data-select-book]")){
            box.checked=selection.has(Number(box.value))
            box.disabled=!box.checked&&selection.size>=limit
        }
    }

    $("bulkSelectVisible").addEventListener("click",()=>{
        if(visibleBooks.length>limit)return
        for(const book of visibleBooks)selection.add(book.id)
        $("bulkClear").disabled=false
        $("bulkClear").focus()
        renderSelection()
    })
    $("bulkClear").addEventListener("click",()=>{
        selection.clear()
        renderSelection("Выбор снят. "+bulkHint)
        if(!$("bulkSelectVisible").disabled)$("bulkSelectVisible").focus()
        else $("staffSearch").focus()
    })
    function setBulkPending(value){
        bulkPending=value
        bulkDialog.setAttribute("aria-busy",String(value))
        $("closeBookBulk").disabled=value
        $("confirmBookBulk").disabled=value
        bulkGenre.disabled=value||bulkAction!=="genre"
    }
    function openBulk(action){
        bulkSnapshot=visibleBooks.filter(book=>selection.has(book.id))
        if(!bulkSnapshot.length)return
        bulkAction=action
        bulkForm.reset()
        bulkForm.hidden=false
        $("bookBulkOutcome").hidden=true
        $("bookBulkResults").replaceChildren()
        notice($("bookBulkMessage"))
        const archival=action==="archive"
        $("bookBulkTitle").textContent=archival?"Архивировать выбранные книги?":"Изменить жанр выбранных книг?"
        $("bookBulkScope").textContent="Выбрано: "+bulkSnapshot.length+". "+(archival?
            "Книги с действующей выдачей или резервом останутся в фонде. История сохранится.":
            "Новый жанр будет применён только к перечисленным книгам.")
        $("bookBulkBooks").replaceChildren(...bulkSnapshot.map(book=>node("li",book.title+" · "+book.author)))
        $("bookBulkGenreField").hidden=archival
        bulkGenre.required=!archival
        $("confirmBookBulk").textContent=archival?"Архивировать":"Изменить жанр"
        setBulkPending(false)
        bulkDialog.showModal()
    }
    $("openBulkArchive").addEventListener("click",()=>openBulk("archive"))
    $("openBulkGenre").addEventListener("click",()=>openBulk("genre"))
    $("closeBookBulk").addEventListener("click",()=>{if(!bulkPending)bulkDialog.close()})
    bulkDialog.addEventListener("cancel",e=>{if(bulkPending)e.preventDefault()})
    bulkDialog.addEventListener("close",()=>{if(!selection.size)$("staffSearch").focus()})
    bulkForm.addEventListener("submit",async e=>{
        e.preventDefault()
        if(bulkPending||!bulkSnapshot.length)return
        const body={book_ids:bulkSnapshot.map(book=>book.id),confirmed:true}
        if(bulkAction==="genre")body.genre_id=Number(bulkGenre.value)
        setBulkPending(true)
        notice($("bookBulkMessage"),"Выполняем операцию…")
        try{
            const data=await api("/api/books/bulk/"+bulkAction,{method:"POST",body})
            const names=new Map(bulkSnapshot.map(book=>[book.id,book.title+" · "+book.author]))
            const summary=$("bookBulkSummary")
            summary.textContent="Изменено: "+data.updated_count+". Без изменений: "+data.unchanged_count+". Отклонено: "+data.rejected_count+"."
            $("bookBulkResults").replaceChildren(...data.rows.map(row=>{
                const item=node("li")
                item.append(node("strong",names.get(row.book_id)||"Книга №"+row.book_id))
                const label=row.status==="updated"?(bulkAction==="archive"?"Архивирована":"Жанр изменён"):
                    row.status==="unchanged"?"Без изменений":"Отклонено"
                const line=node("small")
                line.append(status(label,row.status==="updated"?"good":row.status==="rejected"?"bad":""))
                item.append(line)
                if(row.reason)item.append(node("small",row.reason))
                return item
            }))
            selection.clear()
            bulkSnapshot=[]
            bulkForm.hidden=true
            $("bookBulkOutcome").hidden=false
            notice($("bookBulkMessage"))
            await Promise.all([loadBooks(),loadCirculation()])
            summary.focus()
        }catch(error){notice($("bookBulkMessage"),error.message,true)}
        finally{setBulkPending(false)}
    })

    let state="active", archived=[]
    const tabs=node("div",undefined,"fund-tabs")
    const labels={active:"Активные",archive:"Архив",all:"Все"}
    const genreFilter=node("select")
    genreFilter.setAttribute("aria-label","Жанр в фонде")
    genreFilter.add(new Option("Все жанры",""))
    genreFilter.onchange=()=>renderBooks()
    const result=node("p","","notice")
    result.setAttribute("role","status")
    const exportArchive=node("a","Скачать архив CSV","button button--quiet")
    const bulkRestore=node("button","Восстановить выбранные","button button--primary")
    bulkRestore.type="button"
    bulkRestore.onclick=async()=>{
        bulkRestore.disabled=true
        try{await restoreBooks(visibleBooks.filter(b=>selection.has(b.id)))}
        finally{renderSelection()}
    }
    $("bulkCount").before(bulkRestore)
    for(const [id,title] of Object.entries(labels)){
        const tab=node("button",title)
        tab.type="button"
        tab.dataset.state=id
        tab.onclick=()=>{
            state=id
            selection.clear()
            notice(result)
            renderBooks()
        }
        tabs.append(tab)
    }
    function dateLabel(book){
        if(!book.archived_at)return "Дата неизвестна"
        return new Date(book.archived_at).toLocaleString("ru-RU",{
            timeZone:"Europe/Moscow",dateStyle:"short",timeStyle:"short"
        })+" МСК"
    }
    async function restoreBooks(rows){
        if(!rows.length||!confirm("Вернуть в активный фонд?\n"+rows.map(b=>"«"+b.title+"» · "+b.author).join("\n")))return
        const errors=[]
        let restored=0
        for(const book of rows){
            try{
                await api("/api/library/restore/"+book.id,{method:"POST"})
                restored++
            }catch(e){errors.push(book.title+" — "+e.message)}
        }
        selection.clear()
        await reload()
        notice(result,["Восстановлено: "+restored+" из "+rows.length,...errors].join("\n"),!!errors.length)
        result.scrollIntoView({block:"nearest"})
    }
    function renderBooks(){
        const search=$("staffSearch").value.trim().toLocaleLowerCase()
        const matches=b=>(!genreFilter.value||b.genre_id===Number(genreFilter.value)) &&
            (b.title+" "+b.author).toLocaleLowerCase().includes(search)
        const active=books.filter(matches), inactive=archived.filter(matches)
        const lists={active,archive:inactive,all:[...active,...inactive]}
        const filtered=lists[state]
        for(const tab of tabs.children){
            const id=tab.dataset.state
            tab.textContent=labels[id]+" · "+lists[id].length
            tab.setAttribute("aria-pressed",String(id===state))
        }
        const params=new URLSearchParams({query:search})
        if(genreFilter.value)params.set("genre_id",genreFilter.value)
        exportArchive.href="/api/library/archive/export?"+params
        exportArchive.hidden=state!=="archive"
        bulkRestore.hidden=state!=="archive"
        $("openBulkArchive").hidden=$("openBulkGenre").hidden=state==="archive"
        document.querySelector(".staff-bulk").hidden=state==="all"
        visibleBooks=state==="all"?[]:filtered
        const visible=new Set(visibleBooks.map(book=>book.id))
        const before=selection.size
        for(const id of selection)if(!visible.has(id))selection.delete(id)
        const pruned=before-selection.size
        $("staffBookCount").textContent=`Показано ${filtered.length} из ${state==="active"?books.length:state==="archive"?archived.length:books.length+archived.length}`
        $("staffBooks").replaceChildren(...filtered.map(book=>{
            const tr=node("tr"),title=node("td",undefined,"staff-book-name"),year=node("td",undefined,"staff-book-year"),controls=node("td",undefined,"staff-book-controls"),actions=node("div",undefined,"actions staff-book-actions")
            const yearCaption=node("span","Год: ","staff-year-caption")
            yearCaption.setAttribute("aria-hidden","true")
            year.append(yearCaption,String(book.publication_year??"—"))
            const pick=node("label",undefined,"staff-book-pick"), checkbox=node("input"), caption=node("span")
            checkbox.type="checkbox";checkbox.value=book.id;checkbox.dataset.selectBook=""
            checkbox.setAttribute("aria-label","Выбрать: "+book.title+" · "+book.author)
            checkbox.addEventListener("change",()=>{
                if(checkbox.checked&&selection.size<limit)selection.add(book.id)
                else selection.delete(book.id)
                renderSelection()
            })
            caption.append(node("strong",book.title),node("span",book.author,"muted"))
            pick.append(checkbox,caption);title.append(pick)
            if(state==="all")checkbox.hidden=true
            if(book.archived){
                caption.append(node("small","В архиве · "+dateLabel(book),"archive-date"))
                const details=node("details"), summary=node("summary","Сведения")
                details.append(summary,node("p",[
                    book.genre,book.pdf?"Есть PDF":"Без PDF","Экземпляров: "+book.copies
                ].join(" · ")),node("p","Архивировал: "+(book.archived_by||"неизвестно")),
                    node("p",book.description||"Нет описания"))
                title.append(details)
                actions.append(Shelf.button("Восстановить",()=>restoreBooks([book]),"primary"))
                controls.append(actions)
                tr.append(title,year,controls)
                return tr
            }
            const count=counts.get(book.id)
            if(count)caption.append(node("span",`Экземпляры: ${count.total_count} · Доступно: ${count.available_count}`,"muted"))
            const addCopies=node("button","Экземпляры","button button--quiet")
            addCopies.type="button";addCopies.dataset.addCopies="";addCopies.setAttribute("aria-label",`Добавить экземпляры: ${book.title}`)
            addCopies.addEventListener("click",()=>{copyBookId=book.id;copiesForm.reset();$("copiesBook").textContent=book.title;notice($("copiesMessage"));copiesDialog.showModal()})
            const edit=node("button","Редактировать","button button--quiet"),archive=node("button","Архивировать","button button--danger")
            edit.type=archive.type="button";edit.addEventListener("click",()=>openBook(book))
            archive.addEventListener("click",async()=>{
                if(!confirm(`Архивировать книгу «${book.title}»?`))return
                await busy(archive,async()=>{try{await api(`/api/books/${book.id}/archive`,{method:"POST"});await loadBooks();await loadCirculation();notice($("staffMessage"),"Книга архивирована.")}
                catch(error){notice($("staffMessage"),error.message,true)}})
            })
            actions.append(edit,addCopies,Shelf.button("Файлы и учёт",()=>Shelf.manage(book,reload)),archive);controls.append(actions);tr.append(title,year,controls);return tr
        }))
        if(!filtered.length){const tr=node("tr",undefined,"staff-empty-row"),td=node("td","Книги не найдены.","muted");td.colSpan=3;tr.append(td);$("staffBooks").append(tr)}
        renderSelection(pruned?"Снято с невидимых книг: "+pruned+". "+bulkHint:bulkHint)
    }
    const resetCover=Shelf.preview($("bookCover"))
    function openBook(book){
        resetCover()
        $("bookExtras").hidden=Boolean(book)
        editingId=book?.id??null;form.reset();notice($("bookMessage"));$("copyCountField").hidden=Boolean(book);$("copyCount").disabled=Boolean(book)
        $("formTitle").textContent=book?"Редактирование книги":"Добавление книги"
        if(book){$("title").value=book.title;$("author").value=book.author;$("genre").value=book.genre_id;$("year").value=book.publication_year??""}
        dialog.showModal()
    }
    $("newBook").addEventListener("click",()=>openBook())
    $("closeBook").addEventListener("click",()=>dialog.close())
    $("staffSearch").addEventListener("input",renderBooks)
    form.addEventListener("submit",async e=>{
        e.preventDefault()
        await busy(form.querySelector("button[type=submit]"),async()=>{try{
            const fields={title:$("title").value,author:$("author").value,genre_id:Number($("genre").value),publication_year:$("year").value?Number($("year").value):null,...(editingId?{}:{copies_count:Number($("copyCount").value)})}
            if(editingId) await api("/api/books/"+editingId,{method:"PUT",body:fields})
            else {
                const body=new FormData()
                body.set("metadata",JSON.stringify(fields))
                body.set("description",$("bookDescription").value)
                if($("bookCover").files.length)body.set("cover",$("bookCover").files[0])
                if($("bookPdf").files.length)body.set("pdf",$("bookPdf").files[0])
                await api("/api/books/with-files",{method:"POST",body})
            }
            dialog.close();await loadBooks();await loadCirculation();notice($("staffMessage"),editingId?"Книга изменена.":"Книга добавлена.")
        }catch(error){notice($("bookMessage"),error.message,true)}})
    })
    $("closeCopies").addEventListener("click",()=>copiesDialog.close())
    copiesForm.addEventListener("submit",async e=>{
        e.preventDefault()
        await busy(copiesForm.querySelector("button[type=submit]"),async()=>{try{
            const added=await api(`/api/books/${copyBookId}/copies`,{method:"POST",body:{count:Number($("addCopyCount").value)}})
            copiesDialog.close();await Promise.all([loadBooks(),loadCirculation()])
            notice($("staffMessage"),`Добавлено экземпляров: ${added.length}.`)
        }catch(error){notice($("copiesMessage"),error.message,true)}})
    })
    window.addEventListener("library:books-imported",()=>{
        void Promise.all([loadBooks(),loadCirculation()])
    })
    async function loadBooks(){try{
        const [catalog,stats,archive]=await Promise.all([
            api("/api/books"),api("/api/books/copy-counts"),api("/api/library/archive")
        ])
        archived=archive.map(b=>({...b,archived:true}))
        books=catalog;counts=new Map(stats.map(row=>[row.book_id,row]));renderBooks()
    }catch(error){notice($("staffMessage"),error.message,true)}}
    function selectOptions(el,rows,label,placeholder){
        const previous=el.value
        const base=node("option",placeholder);base.value=""
        el.replaceChildren(base,...rows.map(row=>{const option=node("option",label(row));option.value=row.id;return option}))
        if(rows.some(r=>String(r.id)===previous))el.value=previous
    }
    function matches(text,query){return text.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())}
    function renderReaders(){
        const found=readers.filter(r=>matches(`${r.full_name} ${r.email} ${r.id}`,$("issueReaderSearch").value))
        selectOptions($("issueReader"),found,r=>`${r.full_name} · ${r.email} · №${r.id}`, found.length?"Выберите читателя":"Читатели не найдены")
        renderReservedCopies()
        renderCopies()
    }
    function renderReservedCopies(){
        const reader=Number($("issueReader").value)
        const reserved=reader?copies.filter(copy=>copy.reserved_for===reader):[]
        $("issueReservations").hidden=!reader
        $("issueReservationsEmpty").hidden=Boolean(reserved.length)
        $("issueReservationList").replaceChildren(...reserved.map(copy=>{
            const item=node("li"), button=node("button",undefined,"button button--quiet staff-reservation-pick")
            button.type="button"
            button.append(node("strong",copy.title),node("small",copy.inventory_number,"muted"))
            button.addEventListener("click",()=>{
                if(Number($("issueReader").value)!==reader)return
                $("issueCopySearch").value=""
                renderCopies()
                $("issueCopy").value=String(copy.id)
                updateIssueSubmit()
                $("issueCopy").focus()
            })
            item.append(button)
            return item
        }))
    }
    function renderCopies(){
        const reader=Number($("issueReader").value)
        const found=reader?copies.filter(c=>(c.reserved_for===null||c.reserved_for===reader)
            &&matches(`${c.title} ${c.author} ${c.inventory_number}`,$("issueCopySearch").value)):[]
        selectOptions($("issueCopy"),found,c=>`${c.title} · ${c.inventory_number}${c.reserved_for?" · бронь читателя":""}`,
            !reader?"Сначала выберите читателя":found.length?"Выберите экземпляр":"Нет доступных экземпляров")
        $("issueCopy").disabled=!found.length
        updateIssueSubmit()
    }
    function updateIssueSubmit(){
        const selected=copies.find(copy=>String(copy.id)===$("issueCopy").value)
        const number=$("selectedCopyNumber")
        number.textContent=selected?`Инвентарный номер: ${selected.inventory_number}`:""
        number.hidden=!selected
        $("issueForm").querySelector("button[type=submit]").disabled=!$("issueReader").value||!selected
    }
    $("issueReader").addEventListener("change",()=>{$("issueCopy").value="";renderReservedCopies();renderCopies()})
    $("issueCopy").addEventListener("change",updateIssueSubmit)
    $("issueReaderSearch").addEventListener("input",renderReaders)
    $("issueCopySearch").addEventListener("input",renderCopies)
    const reload=()=>Promise.all([loadBooks(),loadCirculation()])
    const fundTools=node("div",undefined,"shelf-tools")
    $("bookFund").querySelector("header").after(fundTools)
    fundTools.before(tabs)
    fundTools.after(result)
    fundTools.append(genreFilter,exportArchive,Shelf.button("Обновить фонд",reload,"text"))
    const finder=node("input"),mode=node("select"),counter=node("p","","muted")
    finder.type="search";finder.placeholder="Читатель, книга или номер"
    mode.add(new Option("Все выдачи","all"));mode.add(new Option("Просроченные","late"))
    mode.setAttribute("aria-label","Состояние выдачи")
    const bar=node("div",undefined,"shelf-tools"),pages=node("div",undefined,"shelf-tools")
    bar.append(finder,mode,Shelf.button("Обновить",loadCirculation,"text"))
    $("activeIssues").before(bar,counter,pages)
    const issueTools=node("div",undefined,"shelf-tools")
    $("issueForm").before(issueTools)
    issueTools.append(Shelf.button("Все резервы",async()=>{
        await loadCirculation()
        Shelf.reservations(copies,readers,c=>{
            $("issueReaderSearch").value="";renderReaders()
            $("issueReader").value=c.reserved_for;renderReservedCopies()
            $("issueCopySearch").value="";renderCopies();$("issueCopy").value=c.id;updateIssueSubmit()
        })
    }),Shelf.button("Обновить",loadCirculation,"text"))
    let current=[]
    function filterLoans(){
        const late=current.filter(l=>l.late)
        counter.textContent="Просрочено: "+late.length+" · Должников: "+new Set(late.map(l=>l.reader_id)).size
        const rows=(mode.value==="late"?late:current).filter(l=>matches([l.full_name,l.title,l.inventory_number,l.reader_id].join(" "),finder.value))
        Shelf.pager(pages,rows,renderLoans,12)
    }
    finder.oninput=mode.onchange=filterLoans
    async function loadCirculation(){
        try{
            const [options,loans]=await Promise.all([api("/api/loans/options?include_email=true"),api("/api/loans/active")])
            readers=options.readers;copies=options.copies;renderReaders()
            $("activeIssueCount").textContent=String(loans.length)
            current=loans;filterLoans()
        }catch(error){notice($("circulationMessage"),error.message,true)}
    }
    function renderLoans(loans){
            $("activeIssues").replaceChildren(...loans.map(l=>{
                const record=node("article",undefined,"record"),text=node("div"),button=node("button","Принять возврат","button button--primary")
                text.append(node("h3",l.title),node("p",`${l.full_name} · ${l.inventory_number}`),node("p",`Срок возврата: ${l.due_date}`,"staff-loan-due"))
                if(l.late)text.append(status("Просрочка: "+l.late+" дн.","bad"))
                button.type="button";button.addEventListener("click",async()=>{
                    if(!confirm(`Принять возврат «${l.title}»?`))return
                    await busy(button,async()=>{try{await api(`/api/loans/${l.id}/return`,{method:"POST"});await Promise.all([loadBooks(),loadCirculation()]);notice($("returnMessage"),"Возврат оформлен.")}
                    catch(error){notice($("returnMessage"),error.message,true)}})
                });record.append(text,button);return record
            }))
            if(!loans.length)$("activeIssues").append(node("p",current.length?"Выдачи не найдены.":"Активных выдач нет.","muted"))
    }
    $("issueForm").addEventListener("submit",async e=>{
        e.preventDefault()
        if (!$("issueReader").value||!$("issueCopy").value)return
        const selected=copies.find(c=>c.id===Number($("issueCopy").value))
        const other=copies.find(c=>c.book_id===selected?.book_id&&c.id!==selected.id&&c.reserved_for===Number($("issueReader").value))
        if(other&&!confirm("Зарезервирован "+other.inventory_number+". Выдать "+selected.inventory_number+" и освободить прежний экземпляр?"))return
        await busy(e.currentTarget.querySelector("button[type=submit]"),async()=>{try{
            await api("/api/loans",{method:"POST",body:{replace_reservation:other?.reservation_id,user_id:Number($("issueReader").value),copy_id:Number($("issueCopy").value)}})
            await Promise.all([loadBooks(),loadCirculation()]);notice($("circulationMessage"),"Выдача оформлена.")
        }catch(error){await loadCirculation();notice($("circulationMessage"),error.message,true)}})
        updateIssueSubmit()
    })
    ;(async()=>{const user=await ready;if(!["librarian","admin"].includes(user?.role)){deny($("staffMessage"),user);return}
        $("staffPanel").hidden=false
        if(user.role==="admin")fundTools.append(Shelf.button("Жанры",Shelf.genres))
        try{for(const g of await api("/api/books/genres")){const opt=node("option",g.name);opt.value=g.id;$("genre").append(opt);bulkGenre.append(opt.cloneNode(true));genreFilter.append(opt.cloneNode(true))}}catch(error){notice($("staffMessage"),error.message,true)}
        await Promise.all([loadBooks(),loadCirculation()])
    })()
})()
