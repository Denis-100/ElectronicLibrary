(() => {
    const {$,api,ready,notice,node,status,deny,busy}=Library
    const form=$("bookForm"),dialog=$("bookDialog")
    let editingId=null,books=[],copies=[],readers=[],copyBookId=null,counts=new Map()
    const copiesDialog=$("copiesDialog"),copiesForm=$("copiesForm")
    function renderBooks(){
        const search=$("staffSearch").value.trim().toLocaleLowerCase()
        const filtered=books.filter(b=>(b.title+" "+b.author).toLocaleLowerCase().includes(search))
        $("staffBookCount").textContent=`Показано ${filtered.length} из ${books.length}`
        $("staffBooks").replaceChildren(...filtered.map(book=>{
            const tr=node("tr"),title=node("td",undefined,"staff-book-name"),year=node("td",undefined,"staff-book-year"),controls=node("td",undefined,"staff-book-controls"),actions=node("div",undefined,"actions staff-book-actions")
            const yearCaption=node("span","Год: ","staff-year-caption")
            yearCaption.setAttribute("aria-hidden","true")
            year.append(yearCaption,String(book.publication_year??"—"))
            title.append(node("strong",book.title),node("span",book.author,"muted"))
            const count=counts.get(book.id)
            if(count)title.append(node("span",`Экземпляры: ${count.total_count} · Доступно: ${count.available_count}`,"muted"))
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
            actions.append(edit,addCopies,archive);controls.append(actions);tr.append(title,year,controls);return tr
        }))
        if(!filtered.length){const tr=node("tr",undefined,"staff-empty-row"),td=node("td","Книги не найдены.","muted");td.colSpan=3;tr.append(td);$("staffBooks").append(tr)}
    }
    function openBook(book){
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
            await api(editingId?`/api/books/${editingId}`:"/api/books",{method:editingId?"PUT":"POST",body:{title:$("title").value,author:$("author").value,genre_id:Number($("genre").value),publication_year:$("year").value?Number($("year").value):null,...(editingId?{}:{copies_count:Number($("copyCount").value)})}})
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
        const [catalog,stats]=await Promise.all([api("/api/books"),api("/api/books/copy-counts")])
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
        renderCopies()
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
    $("issueReader").addEventListener("change",()=>{$("issueCopy").value="";renderCopies()})
    $("issueCopy").addEventListener("change",updateIssueSubmit)
    $("issueReaderSearch").addEventListener("input",renderReaders)
    $("issueCopySearch").addEventListener("input",renderCopies)
    async function loadCirculation(){
        try{
            const [options,loans]=await Promise.all([api("/api/loans/options?include_email=true"),api("/api/loans/active")])
            readers=options.readers;copies=options.copies;renderReaders()
            $("activeIssueCount").textContent=String(loans.length)
            $("activeIssues").replaceChildren(...loans.map(l=>{
                const record=node("article",undefined,"record"),text=node("div"),button=node("button","Принять возврат","button button--primary")
                text.append(node("h3",l.title),node("p",`${l.full_name} · ${l.inventory_number}`),node("p",`Срок возврата: ${l.due_date}`,"staff-loan-due"))
                button.type="button";button.addEventListener("click",async()=>{
                    if(!confirm(`Принять возврат «${l.title}»?`))return
                    await busy(button,async()=>{try{await api(`/api/loans/${l.id}/return`,{method:"POST"});await Promise.all([loadBooks(),loadCirculation()]);notice($("returnMessage"),"Возврат оформлен.")}
                    catch(error){notice($("returnMessage"),error.message,true)}})
                });record.append(text,button);return record
            }))
            if(!loans.length)$("activeIssues").append(node("p","Активных выдач нет.","muted"))
        }catch(error){notice($("circulationMessage"),error.message,true)}
    }
    $("issueForm").addEventListener("submit",async e=>{
        e.preventDefault()
        if (!$("issueReader").value||!$("issueCopy").value)return
        await busy(e.currentTarget.querySelector("button[type=submit]"),async()=>{try{
            await api("/api/loans",{method:"POST",body:{user_id:Number($("issueReader").value),copy_id:Number($("issueCopy").value)}})
            await Promise.all([loadBooks(),loadCirculation()]);notice($("circulationMessage"),"Выдача оформлена.")
        }catch(error){await loadCirculation();notice($("circulationMessage"),error.message,true)}})
        updateIssueSubmit()
    })
    ;(async()=>{const user=await ready;if(!["librarian","admin"].includes(user?.role)){deny($("staffMessage"),user);return}
        $("staffPanel").hidden=false
        try{for(const g of await api("/api/books/genres")){const opt=node("option",g.name);opt.value=g.id;$("genre").append(opt)}}catch(error){notice($("staffMessage"),error.message,true)}
        await Promise.all([loadBooks(),loadCirculation()])
    })()
})()
