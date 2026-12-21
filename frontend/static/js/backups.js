/* Панель резервного копирования: доступ и операции подтверждает сервер. */
(() => {
    const {$,api,ready,notice,node,status,deny,openLogin}=Library
    const base="/api/admin/backups"
    const panel=$("backupsPanel"), rows=$("backupRows"), message=$("backupsMessage")
    const create=$("createBackup"), dialog=$("backupRestoreDialog"), close=$("closeBackupRestore")
    const restoreMessage=$("restoreBackupMessage"), confirm=$("confirmBackupRestore")
    const login=$("loginAfterBackupRestore")
    const names={
        verified:["Проверена","good"],
        invalid:["Не прошла проверку","bad"],
        unverified:["Не проверена","warn"],
    }
    const numbers=new Intl.NumberFormat("ru-RU",{maximumFractionDigits:1})
    const dates=new Intl.DateTimeFormat("ru-RU",{dateStyle:"medium",timeStyle:"short"})
    let pending=false, allowed=false, picked=null

    function date(value){
        if(!value)return "дата неизвестна"
        const parsed=new Date(value)
        return Number.isNaN(parsed.getTime())?"дата неизвестна":dates.format(parsed)
    }

    function size(value){
        const bytes=Number(value)
        if(value==null||!Number.isSafeInteger(bytes)||bytes<0)return "неизвестен"
        if(bytes>=1024*1024)return numbers.format(bytes/(1024*1024))+" МБ"
        if(bytes>=1024)return numbers.format(bytes/1024)+" КБ"
        return numbers.format(bytes)+" Б"
    }

    function available(){
        create.disabled=pending||!allowed
        for(const button of rows.querySelectorAll("button")){
            button.disabled=pending||!allowed||button.dataset.unavailable==="true"
        }
        close.disabled=pending
        confirm.disabled=pending||!allowed||!picked
        panel.setAttribute("aria-busy",String(pending))
        dialog.setAttribute("aria-busy",String(pending&&dialog.open))
    }

    function render(backups){
        rows.replaceChildren(...backups.map(backup=>{
            const tr=node("tr"), identity=node("td"), storage=node("td"), verified=node("td"), action=node("td")
            identity.append(node("strong",date(backup.created_at)),node("small",backup.kind==="safety"?"Страховочная":"Ручная","muted"))
            storage.textContent="Размер: "+size(backup.size)
            const description=Object.hasOwn(names,backup.status)?names[backup.status]:["Состояние неизвестно","warn"]
            verified.append(status(...description))
            if(backup.verified_at)verified.append(node("small","Последняя проверка: "+date(backup.verified_at),"muted"))
            const buttons=node("div",undefined,"actions backups-actions")
            const verify=node("button","Проверить","button button--quiet")
            const restore=node("button","Восстановить","button button--danger")
            verify.type=restore.type="button"
            verify.dataset.verifyBackup=backup.id
            restore.dataset.restoreBackup=backup.id
            restore.dataset.unavailable=String(backup.status!=="verified")
            verify.setAttribute("aria-label","Проверить копию от "+date(backup.created_at))
            restore.setAttribute("aria-label","Восстановить из копии от "+date(backup.created_at))
            verify.addEventListener("click",()=>void verifyBackup(backup.id))
            restore.addEventListener("click",()=>openRestore(backup))
            buttons.append(verify,restore);action.append(buttons)
            tr.append(identity,storage,verified,action)
            return tr
        }))
        $("backupList").hidden=!backups.length
        $("backupsEmpty").hidden=Boolean(backups.length)
        available()
    }

    async function refresh(){
        const result=await api(base)
        render(result.backups)
    }

    function setPending(value){
        pending=value
        available()
    }

    function loginRequired(){
        allowed=false
        picked=null
        rows.replaceChildren()
        panel.hidden=true
        for(const id of ["accountStatus","signOut"])$(id).hidden=true
        $("signIn").hidden=false
        for(const link of document.querySelectorAll("[data-member],[data-admin],[data-staff]"))link.hidden=true
    }

    async function runListAction(path,text,success,focus){
        if(pending||!allowed)return
        setPending(true)
        notice(message,text)
        try{
            const data=await api(path,{method:"POST"})
            try{
                await refresh()
                notice(message,success(data.backup),data.backup?.status==="invalid")
            }catch(error){
                if(error.status===401)loginRequired()
                notice(message,success(data.backup)+" Не удалось обновить список: "+error.message,true)
            }
        }catch(error){
            if(error.status===401)loginRequired()
            else if(error.status!==403){
                try{await refresh()}catch{/* Не скрываем ошибку операции ошибкой списка. */}
            }
            notice(message,error.message,true)
        }finally{
            setPending(false)
            if(allowed)focus?.()
        }
    }

    create.addEventListener("click",()=>void runListAction(
        base,"Создаём и проверяем копию. Это может занять время…",
        backup=>backup?.status==="verified"?"Копия создана и проверена.":"Копия создана, но проверка не подтверждена.",
        ()=>create.focus()
    ))

    function verifyBackup(id){
        return runListAction(base+"/"+encodeURIComponent(id)+"/verify",
            "Проверяем копию. Это может занять время…",
            backup=>backup?.status==="verified"?"Копия проверена и пригодна к восстановлению.":"Копия не прошла проверку.",
            ()=>[...rows.querySelectorAll("[data-verify-backup]")].find(button=>button.dataset.verifyBackup===id)?.focus()
        )
    }

    function openRestore(backup){
        if(pending||!allowed||backup.status!=="verified")return
        picked=backup
        dialog.setAttribute("aria-describedby","backupRestoreSelection backupRestoreConsequences")
        $("backupRestoreSelection").textContent="Копия от "+date(backup.created_at)+". Размер файла: "+size(backup.size)+"."
        $("backupRestoreConfirmation").hidden=false
        login.hidden=true
        notice(restoreMessage)
        available()
        dialog.showModal()
    }

    close.addEventListener("click",()=>{if(!pending)dialog.close()})
    dialog.addEventListener("cancel",e=>{if(pending)e.preventDefault()})
    dialog.addEventListener("close",()=>{picked=null;available();if(!allowed)$("signIn").focus()})
    login.addEventListener("click",()=>{dialog.close();openLogin()})
    confirm.addEventListener("click",async()=>{
        if(pending||!allowed||!picked)return
        const id=picked.id
        setPending(true)
        notice(restoreMessage,"Проверяем копии и восстанавливаем данные. Не закрывайте страницу…")
        try{
            const result=await api(base+"/"+encodeURIComponent(id)+"/restore",{method:"POST",body:{confirmed:true}})
            loginRequired()
            $("backupRestoreConfirmation").hidden=true
            login.hidden=false
            dialog.setAttribute("aria-describedby","restoreBackupMessage")
            const text=(typeof result.message==="string"?result.message+" ":"Данные восстановлены. ")+
                (result.safety_backup_id?"Страховочная копия сохранена. Код: "+result.safety_backup_id+". ":"")+"Войдите снова."
            notice(message,text)
            notice(restoreMessage,text)
            login.focus()
        }catch(error){
            if(error.status===401||!error.status||error.status>=500){
                loginRequired()
                $("backupRestoreConfirmation").hidden=true
                login.hidden=false
                dialog.setAttribute("aria-describedby","restoreBackupMessage")
                const text=error.status===401?
                    "Сессия истекла. Войдите снова, чтобы проверить состояние.":
                    "Не удалось подтвердить результат восстановления. Не повторяйте операцию, пока не проверите состояние данных и список копий.";
                notice(message,text,true)
                notice(restoreMessage,text,true)
                login.focus()
            }else{
                notice(restoreMessage,error.message,true)
            }
        }finally{setPending(false)}
    })

    ;(async()=>{
        const user=await ready
        if(user?.role!=="admin"){deny(message,user);return}
        allowed=true
        panel.hidden=false
        setPending(true)
        notice(message,"Загружаем список копий…")
        try{await refresh();notice(message)}
        catch(error){if(error.status===401)loginRequired();notice(message,error.message,true)}
        finally{setPending(false)}
    })()
})()
