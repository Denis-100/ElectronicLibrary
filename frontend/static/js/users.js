(() => {
    const {$,api,ready,notice,node,status,roleNames,deny,busy}=Library
    const form=$("usersFilters"),list=$("usersBody")
    let timer,controller,activityRequest
    const activityDialog=$("userActivityDialog")
    const number=new Intl.NumberFormat("ru-RU")
    const dateTime=new Intl.DateTimeFormat("ru-RU",{dateStyle:"medium",timeStyle:"short",timeZone:"Europe/Moscow"})
    const activityLabels={login:"Вход",logout:"Выход",register:"Регистрация",update_profile:"Изменение профиля",
        change_password:"Смена пароля",change_user_access:"Изменение доступа",create_book:"Добавление книги",
        update_book:"Редактирование книги",archive_book:"Архивирование книги",reserve_book:"Резервирование",
        issue_book:"Выдача книги",return_book:"Возврат книги",cancel_reservation:"Отмена резервирования"}
    const relationLabels={actor:"Действие пользователя",subject:"Действие с аккаунтом",both:"Собственное действие с аккаунтом"}
    function activityTime(value){
        const time=node("time",dateTime.format(new Date(value)))
        time.dateTime=value
        return time
    }
    function journalHref(key,id){return "/logs?"+new URLSearchParams({[key]:String(id)})}
    function renderActivity(data){
        const {user,last_successful_login,actions_performed,actions_about_account,recent}=data
        $("userActivityIdentity").textContent=`${user.full_name} · №${user.id} · ${roleNames[user.role]} · ${user.is_active?"активен":"заблокирован"}`
        $("userActivityLastLogin").replaceChildren(last_successful_login?activityTime(last_successful_login):"Нет успешных входов в журнале")
        $("userActivityPerformed").textContent=number.format(actions_performed)
        $("userActivityAbout").textContent=number.format(actions_about_account)
        $("userActivityActorLog").href=journalHref("user_id",user.id)
        $("userActivitySubjectLog").href=journalHref("subject_user_id",user.id)
        $("userActivityRecent").replaceChildren(...recent.map(event=>{
            const item=node("li"),entry=node("div",undefined,"admin-activity-entry")
            entry.append(node("strong",activityLabels[event.action]||event.action),
                node("span",relationLabels[event.relation],"admin-activity-hint"))
            item.append(entry,activityTime(event.created_at),
                status(event.result==="success"?"Успешно":"Ошибка",event.result==="success"?"good":"bad"))
            return item
        }))
        $("userActivityEmpty").hidden=recent.length>0
        $("userActivityBody").hidden=false
        notice($("userActivityMessage"))
    }
    async function openUserActivity(user){
        activityRequest?.abort()
        const request=new AbortController();activityRequest=request
        $("userActivityBody").hidden=true
        $("userActivityIdentity").textContent=`${user.full_name} · №${user.id}`
        notice($("userActivityMessage"),"Загружаем активность…")
        if(!activityDialog.open)activityDialog.showModal()
        try{
            const data=await api(`/api/users/${user.id}/activity`,{signal:request.signal})
            if(!request.signal.aborted&&activityDialog.open)renderActivity(data)
        }catch(error){
            if(!request.signal.aborted)notice($("userActivityMessage"),error.message,true)
        }
    }
    $("closeUserActivity").addEventListener("click",()=>activityDialog.close())
    activityDialog.addEventListener("close",()=>{if(!activityDialog.open)activityRequest?.abort()})
    function labelCell(cell, title) {
        const label = node("span",title,"table-cell-label")
        label.setAttribute("aria-hidden","true")
        cell.prepend(label)
    }
    function row(user){
        const tr=node("tr"),identity=node("td"),name=node("strong",user.full_name),email=node("span",user.email+" · №"+user.id,"muted")
        const activity=node("button","Активность","button button--quiet user-row-activity")
        activity.type="button";activity.dataset.userActivity=user.id
        activity.setAttribute("aria-label",`Активность: ${user.full_name}`)
        activity.addEventListener("click",()=>openUserActivity(user))
        identity.append(name,email,activity)
        const role=node("td"),select=node("select")
        select.setAttribute("aria-label",`Роль: ${user.full_name}`)
        for(const [key,label] of Object.entries(roleNames)){const opt=node("option",label);opt.value=key;opt.selected=key===user.role;select.append(opt)}
        role.append(select)
        const state=node("td");state.append(status(user.is_active?"Активен":"Заблокирован",user.is_active?"good":"bad"))
        const controls=node("td"), actions=node("div",undefined,"actions"), save=node("button","Сохранить роль","button button--quiet"), toggle=node("button",user.is_active?"Заблокировать":"Разблокировать",user.is_active?"button button--danger":"button button--primary")
        save.type=toggle.type="button";save.disabled=true
        select.addEventListener("change",()=>{save.disabled=select.value===user.role})
        save.addEventListener("click",async()=>{
            if(!confirm(`Изменить роль ${user.full_name} на «${roleNames[select.value]}»?`))return
            await busy(save,async()=>{try{await api(`/api/users/${user.id}/role`,{method:"PATCH",body:{role:select.value}});await load();notice($("usersMessage"),"Роль изменена.");const me=await api("/api/auth/me");if(me.role!=="admin")location.assign("/")}catch(error){notice($("usersMessage"),error.message,true)}})
        })
        toggle.addEventListener("click",async()=>{
            if(!confirm(`${toggle.textContent} аккаунт ${user.full_name}?`))return
            await busy(toggle,async()=>{try{await api(`/api/users/${user.id}/active`,{method:"PATCH",body:{is_active:!user.is_active}});await load();notice($("usersMessage"),"Статус изменён.")}catch(error){notice($("usersMessage"),error.message,true)}})
        })
        actions.append(save,toggle);controls.append(actions)
        labelCell(role,"Роль");labelCell(state,"Статус");labelCell(controls,"Действия")
        tr.append(identity,role,state,controls);return tr
    }
    async function load(){
        clearTimeout(timer);controller?.abort();controller=new AbortController();const signal=controller.signal
        const params=new URLSearchParams()
        for(const [id,key] of Object.entries({usersSearch:"query",usersRole:"role",usersStatus:"is_active"})){if($(id).value)params.set(key,$(id).value)}
        notice($("usersMessage"),"Загрузка пользователей…")
        try{
            const users=await api("/api/users?"+params,{signal})
            if(signal.aborted)return
            $("usersCount").textContent=users.length;$("usersActive").textContent=users.filter(u=>u.is_active).length;$("usersBlocked").textContent=users.filter(u=>!u.is_active).length
            list.replaceChildren(...users.map(row))
            notice($("usersMessage"),users.length?"":"По заданным фильтрам пользователи не найдены.")
        }catch(error){if(!signal.aborted){list.replaceChildren();notice($("usersMessage"),error.message,true);if([401,403].includes(error.status)){$("usersPanel").hidden=true;deny($("usersMessage"),error.status===403)}}}
    }
    form.addEventListener("submit",e=>{e.preventDefault();load()})
    form.addEventListener("reset",()=>setTimeout(load,0))
    $("usersSearch").addEventListener("input",()=>{clearTimeout(timer);controller?.abort();timer=setTimeout(load,300)})
    $("usersRole").addEventListener("change",load);$("usersStatus").addEventListener("change",load)
    ;(async()=>{const user=await ready;if(user?.role!=="admin"){deny($("usersMessage"),user);return}$("usersPanel").hidden=false;await load()})()
})()
