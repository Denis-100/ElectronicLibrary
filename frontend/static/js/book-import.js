/* CSV preview and confirmation for the staff book fund. */
(() => {
    const {$,api,node,notice,status}=Library
    const base="/api/books/import"
    const maxBytes=1024*1024
    const dialog=$("bookImportDialog")
    const form=$("bookImportForm")
    const fileInput=$("bookImportFile")
    const message=$("bookImportMessage")
    const confirmButton=$("confirmBookImport")
    const reportLink=$("downloadBookImportReport")
    const summary=$("bookImportSummary")
    let previewId=null, pending=false, reportUrl=null

    function clearResult(){
        previewId=null
        form.hidden=false
        $("bookImportDetails").hidden=true
        $("bookImportRows").replaceChildren()
        confirmButton.hidden=true
        confirmButton.disabled=true
        reportLink.hidden=true
        reportLink.removeAttribute("href")
        if(reportUrl){URL.revokeObjectURL(reportUrl);reportUrl=null}
    }

    function setPending(value){
        pending=value
        dialog.setAttribute("aria-busy",String(value))
        $("closeBookImport").disabled=value
        fileInput.disabled=value
        $("previewBookImport").disabled=value
        $("restartBookImport").disabled=value
        confirmButton.disabled=value||!previewId
    }

    function render(data,confirmed){
        $("bookImportSectionTitle").textContent=confirmed?"Результат импорта":"Предварительный просмотр"
        const count=confirmed?data.imported_count:data.ready_count
        summary.textContent=(confirmed?"Импортировано: ":"Готово к импорту: ")+count+". Отклонено: "+data.rejected_count+"."
        const rows=document.createDocumentFragment()
        for(const entry of data.rows){
            const tr=node("tr")
            const id=node("td","Строка "+entry.line)
            const book=node("td")
            book.append(node("strong",entry.title||"Без названия"),node("small",entry.author||"Автор не указан","muted"))
            const metadata=node("td",(entry.genre||"Жанр не указан")+(entry.publication_year?" · "+entry.publication_year:""))
            metadata.append(node("small","Экземпляры: "+(entry.copies??"—"),"muted"))
            const result=node("td")
            const rejected=entry.status==="rejected"
            result.append(status(rejected?"Отклонено":confirmed?"Импортировано":"Готово",rejected?"bad":"good"))
            if(entry.reason)result.append(node("small",entry.reason))
            tr.append(id,book,metadata,result)
            rows.append(tr)
        }
        $("bookImportRows").replaceChildren(rows)
        $("bookImportTable").hidden=!data.rows.length
        $("bookImportDetails").hidden=false
        form.hidden=true
        confirmButton.hidden=confirmed||count<1
        if(data.rejected_count&&typeof data.report_csv==="string"&&data.report_csv){
            reportUrl=URL.createObjectURL(new Blob([data.report_csv],{type:"text/csv;charset=utf-8"}))
            reportLink.href=reportUrl
            reportLink.hidden=false
        }
        summary.focus()
    }

    $("openBookImport").addEventListener("click",()=>{
        form.reset()
        clearResult()
        notice(message)
        dialog.showModal()
    })
    $("closeBookImport").addEventListener("click",()=>{if(!pending)dialog.close()})
    dialog.addEventListener("cancel",e=>{if(pending)e.preventDefault()})
    dialog.addEventListener("close",clearResult)
    fileInput.addEventListener("change",()=>{clearResult();notice(message)})

    $("restartBookImport").addEventListener("click",()=>{
        if(pending)return
        form.reset()
        clearResult()
        notice(message)
        fileInput.focus()
    })

    form.addEventListener("submit",async e=>{
        e.preventDefault()
        if(pending)return
        clearResult()
        const file=fileInput.files[0]
        if(!file||!file.name.toLowerCase().endsWith(".csv")){
            notice(message,"Выберите файл с расширением .csv.",true)
            return
        }
        if(file.size===0||file.size>maxBytes){
            notice(message,file.size===0?"Файл пуст.":"Файл больше 1 МБ.",true)
            return
        }
        setPending(true)
        notice(message,"Проверяем файл…")
        try{
            const response=await fetch(base+"/preview",{
                method:"POST",cache:"no-store",headers:{"Content-Type":"text/csv"},body:file
            })
            const data=await response.json().catch(()=>null)
            if(!response.ok||!data)throw new Error(typeof data?.detail==="string"?data.detail:"Не удалось проверить файл.")
            previewId=data.ready_count>0?data.preview_id:null
            render(data,false)
            notice(message,previewId?"Проверьте строки перед подтверждением.":"Нет строк, готовых к импорту.")
        }catch(error){notice(message,error.message,true)}
        finally{setPending(false)}
    })

    confirmButton.addEventListener("click",async()=>{
        if(pending||!previewId)return
        const submitted=previewId
        setPending(true)
        notice(message,"Импортируем книги…")
        try{
            const data=await api(base+"/confirm",{method:"POST",body:{preview_id:submitted}})
            clearResult()
            render(data,true)
            notice(message,data.imported_count?"Импорт завершён.":"Ни одной книги не импортировано.")
            if(data.imported_count)window.dispatchEvent(new Event("library:books-imported"))
        }catch(error){
            previewId=null
            confirmButton.hidden=true
            if(error.status===401||error.status===403){
                notice(message,"Нет доступа к импорту. Войдите как сотрудник.",true)
            }else{
                window.dispatchEvent(new Event("library:books-imported"))
                notice(message,"Не удалось подтвердить результат. Проверьте фонд, затем проверьте файл заново.",true)
            }
        }finally{setPending(false)}
    })
})()
